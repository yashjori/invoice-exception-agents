"""The LangGraph graph.

  intake -> orchestrator -> (specialists the plan calls, one after another) -> decide
         -> plan_followup -> (email_reader, draft_vendor_email if the plan calls them)
         -> validate_result -> write_outputs -> END

The orchestrator's plan lists every specialist with a reason for calling or skipping it.
The conditional edges read that plan, so different invoices take different routes.
"""
import operator
import uuid
from typing import Annotated, TypedDict

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph

from app import orchestrator
from app.errors import CaseError
from app.decide import DECISION_FOR, POLICY_SECTION, main_reason, needs_human
from app.llm.call_log import JsonlCallLogger, shared_logger
from app.llm.factory import make_model
from app.llm.retry import DailyQuotaExhausted
from app.models import Finding, Result
from app.specialists import duplicate, email_reader, gst, price, quantity, vendor_email, vendor_risk
from app.tools.data_tools import (
    get_agreements, get_grn, get_grn_lines, get_invoice, get_invoice_lines, get_po, get_vendor, get_vendor_email,
)
from app.tools.write_tools import write_erp_status, write_vendor_email

STEP_CAP = 25  # the longest route is 13 steps; this stops any loop long before it runs away

CHECKS = {"duplicate": duplicate.run, "vendor_risk": vendor_risk.run, "quantity": quantity.run,
          "price": price.run, "gst": gst.run}
CHECK_NAMES = list(CHECKS)


class State(TypedDict, total=False):
    case_id: str
    invoice_id: str
    trace_id: str
    invoice: dict
    invoice_lines: list[dict]
    vendor: dict
    po: dict | None
    grn: dict | None
    grn_lines: list[dict]
    agreements: list[dict]
    email_text: str | None
    plan: dict
    followup_plan: dict
    done: list[str]
    findings: Annotated[list[dict], operator.add]
    decision: dict
    email_insight: dict | None
    vendor_email: dict | None
    result: dict


def intake(state: State) -> dict:
    """Load everything about the invoice through the tools. Nothing is judged here."""
    invoice = get_invoice.invoke({"invoice_id": state["invoice_id"]})
    if invoice is None:
        raise CaseError(f"Invoice {state['invoice_id']} was not found")
    po = get_po.invoke({"po_id": invoice["po_id"]})
    grn = get_grn.invoke({"po_id": invoice["po_id"]}) if po else None
    vendor = get_vendor.invoke({"vendor_id": invoice["vendor_id"]})
    if vendor is None:
        raise CaseError(f"Vendor {invoice['vendor_id']} was not found")
    return {
        "invoice": invoice, "vendor": vendor, "po": po, "grn": grn,
        "invoice_lines": get_invoice_lines.invoke({"invoice_id": invoice["invoice_id"]}),
        "grn_lines": get_grn_lines.invoke({"grn_id": grn["grn_id"]}) if grn else [],
        "agreements": get_agreements.invoke({"vendor_id": invoice["vendor_id"]}),
        "email_text": get_vendor_email.invoke({"invoice_id": invoice["invoice_id"]}),
        "done": [], "findings": [],
    }


def check_finding(finding: Finding, state: State) -> None:
    """Check a specialist's answer against the tool data: every line it names must be on this invoice."""
    known = {l["line_id"] for l in state["invoice_lines"]} | {state["invoice"]["invoice_id"]}
    unknown = [i.line_id for i in finding.issues if i.line_id not in known]
    if unknown:
        raise ValueError(f"{finding.check} named lines that are not on the invoice: {unknown}")


def make_orchestrator(logger: JsonlCallLogger):
    def orchestrate(state: State) -> dict:
        facts = {"po_exists": state["po"] is not None, "grn_exists": state["grn"] is not None,
                 "vendor_status": state["vendor"]["status"], "has_agreement": bool(state["agreements"]),
                 "has_email": state["email_text"] is not None}
        plan = orchestrator.plan_checks(facts)
        logger.event(type="plan", case_id=state["case_id"], trace_id=state["trace_id"], facts=facts, **plan.model_dump())
        return {"plan": plan.model_dump()}
    return orchestrate


def make_specialist_node(name: str):
    def node(state: State) -> dict:
        finding = CHECKS[name](state)
        check_finding(finding, state)
        return {"findings": [finding.model_dump()], "done": state["done"] + [name]}
    return node


def decide(state: State) -> dict:
    """Combine the findings into the reason, decision and citations (Policy 7)."""
    invoice = state["invoice"]
    findings = [Finding(**f) for f in state["findings"]]
    reasons = []
    if state["po"] is None:
        reasons.append("UNKNOWN_PO")
    elif state["grn"] is None:
        reasons.append("MISSING_GRN")
    for f in findings:
        reasons += f.reasons
    reason = main_reason(reasons)
    decision = DECISION_FOR[reason]

    citations = []
    for f in findings:
        citations += f.citations
    if state["po"]:
        citations.append(state["po"]["po_id"])
    else:
        citations += [invoice["invoice_id"], invoice["po_id"]]
    if state["grn"]:
        citations.append(state["grn"]["grn_id"])
    citations.append(POLICY_SECTION[reason])

    issues = [i.model_dump() for f in findings for i in f.issues]
    return {"decision": {
        "reason": reason, "decision": decision, "reasons": reasons,
        "needs_human": needs_human(decision, invoice["total"]),
        "citations": list(dict.fromkeys(citations)), "issues": issues,
    }}


def make_followup_planner(logger: JsonlCallLogger):
    def plan_followup(state: State) -> dict:
        d = state["decision"]
        plan = orchestrator.plan_followup(d["decision"], d["reasons"], state["email_text"] is not None)
        logger.event(type="plan", case_id=state["case_id"], trace_id=state["trace_id"], **plan.model_dump())
        return {"followup_plan": plan.model_dump()}
    return plan_followup


def make_agent_nodes(model, logger: JsonlCallLogger):
    """The two Gemini nodes. The model is built only when one of them actually runs."""
    cache = {}

    def get_model(role: str):
        if model is not None:
            return model
        if role not in cache:
            cache[role] = make_model(role)
        return cache[role]

    def read_email(state: State) -> dict:
        meta = {"case_id": state["case_id"], "trace_id": state["trace_id"]}
        insight = email_reader.run(get_model("email"), logger, meta, state["invoice_id"],
                                   state["email_text"], state["agreements"])
        return {"email_insight": insight, "done": state["done"] + ["email_reader"]}

    def draft_email(state: State) -> dict:
        meta = {"case_id": state["case_id"], "trace_id": state["trace_id"]}
        d = state["decision"]
        email, source = vendor_email.run(get_model("drafter"), logger, meta, state["invoice"], state["vendor"],
                                         d["issues"], d["reasons"])
        return {"vendor_email": {**email.model_dump(), "source": source},
                "done": state["done"] + ["draft_vendor_email"]}

    return read_email, draft_email


def validate_result(state: State) -> dict:
    """Build the result, check it with its Pydantic model, and check it against the tool data."""
    d, invoice = state["decision"], state["invoice"]
    notes = []
    insight = state.get("email_insight")
    if insight:
        notes.append("Vendor email: " + insight["summary"])
        if insight["contains_instructions"]:
            notes.append("The vendor email contains instructions; they were ignored (Policy 10.1).")
        if insight["cites_agreement_id"] and not insight["agreement_on_file"]:
            notes.append(f"The email cites {insight['cites_agreement_id']}, which is not a signed agreement on file for this vendor.")
    result = Result(
        case_id=state["case_id"], decision=d["decision"], reason_code=d["reason"], amount=invoice["total"],
        citations=d["citations"], needs_human=d["needs_human"], trace_id=state["trace_id"],
        other_reasons=[r for r in dict.fromkeys(d["reasons"]) if r != d["reason"]],
        lines=d["issues"], checks_run=[n for n in state["done"] if n in CHECK_NAMES], notes=notes,
        vendor_email_source=(state.get("vendor_email") or {}).get("source"),
    )
    failing = {i["line_id"] for i in d["issues"] if i["line_id"] != invoice["invoice_id"]}
    if not failing <= set(result.citations):
        raise ValueError(f"result does not cite every failing line: {failing - set(result.citations)}")
    if d["decision"] == "hold" and not state.get("vendor_email"):
        raise ValueError("a hold needs a vendor email")
    return {"result": result.model_dump()}


def write_outputs(state: State) -> dict:
    """Write to the mock ERP, only now that the result is final and checked.

    The vendor email goes first and the ERP line last, so an ERP line (the record that the invoice
    was held) never exists without its email.
    """
    r = state["result"]
    if r["decision"] == "hold":
        e = state["vendor_email"]
        write_vendor_email.invoke({"invoice_id": state["invoice_id"], "to": state["vendor"]["name"],
                                   "subject": e["subject"], "body": e["body"]})
    write_erp_status.invoke({"invoice_id": state["invoice_id"], "status": r["decision"], "reason": r["reason_code"]})
    return {}


def build_graph(model=None, logger: JsonlCallLogger | None = None):
    """Build the graph. Tests pass a fake model; real runs leave it None."""
    logger = logger or shared_logger()
    read_email, draft_email = make_agent_nodes(model, logger)
    g = StateGraph(State)
    g.add_node("intake", intake)
    g.add_node("orchestrator", make_orchestrator(logger))
    for name in CHECK_NAMES:
        g.add_node(name, make_specialist_node(name))
    g.add_node("decide", decide)
    g.add_node("plan_followup", make_followup_planner(logger))
    g.add_node("email_reader", read_email)
    g.add_node("draft_vendor_email", draft_email)
    g.add_node("validate_result", validate_result)
    g.add_node("write_outputs", write_outputs)

    g.add_edge(START, "intake")
    g.add_edge("intake", "orchestrator")

    def after_checks(state: State) -> str:
        return orchestrator.next_step(state["plan"], state["done"], "decide")

    for source in ["orchestrator", *CHECK_NAMES]:
        g.add_conditional_edges(source, after_checks, {n: n for n in [*CHECK_NAMES, "decide"]})
    g.add_edge("decide", "plan_followup")

    def after_followup(state: State) -> str:
        return orchestrator.next_step(state["followup_plan"], state["done"], "validate_result")

    for source in ["plan_followup", "email_reader", "draft_vendor_email"]:
        g.add_conditional_edges(source, after_followup,
                                {n: n for n in ["email_reader", "draft_vendor_email", "validate_result"]})
    g.add_edge("validate_result", "write_outputs")
    g.add_edge("write_outputs", END)
    return g.compile()


def run_invoice(case_id: str, invoice_id: str, model=None, logger=None) -> dict:
    """Run the graph for one invoice. It either returns a checked result or raises:
    DailyQuotaExhausted (Gemini's daily quota is gone) or CaseError (anything else that stops the run).
    A run that raises writes nothing, because writing is the last step."""
    graph = build_graph(model, logger)
    try:
        final = graph.invoke(
            {"case_id": case_id, "invoice_id": invoice_id, "trace_id": uuid.uuid4().hex},
            config={"recursion_limit": STEP_CAP})
    except (CaseError, DailyQuotaExhausted):
        raise
    except GraphRecursionError as e:
        raise CaseError(f"{invoice_id}: the graph went over its step cap of {STEP_CAP}") from e
    except Exception as e:
        raise CaseError(f"{invoice_id}: {type(e).__name__}: {e}") from e
    return final["result"]

import pytest
from langchain_core.exceptions import OutputParserException
from pydantic import ValidationError

from app import orchestrator
from app.llm.agent import AgentFailed, ask_agent
from app.llm.call_log import JsonlCallLogger
from app.models import EmailInsight, Finding, Plan, PlanStep, Result, VendorEmail
from app.specialists import email_reader, vendor_email
from tests.unit.conftest import FakeModel

FACTS = {"po_exists": True, "grn_exists": True, "vendor_status": "active", "has_agreement": False, "has_email": False}


def plan_of(**changes):
    return {s.name: s for s in orchestrator.plan_checks({**FACTS, **changes}).steps}


# ---- the orchestrator's plan ----

def test_normal_invoice_runs_all_five_checks_and_every_step_has_a_reason():
    steps = plan_of()
    assert all(s.run for s in steps.values()) and all(s.reason for s in steps.values())
    assert list(steps) == ["duplicate", "vendor_risk", "quantity", "price", "gst"]


def test_unknown_po_skips_quantity_and_price_but_still_checks_gst():
    steps = plan_of(po_exists=False, grn_exists=False)
    assert not steps["quantity"].run and "PO does not exist" in steps["quantity"].reason
    assert not steps["price"].run and steps["gst"].run and steps["duplicate"].run


def test_missing_grn_skips_only_quantity():
    steps = plan_of(grn_exists=False)
    assert not steps["quantity"].run and "goods receipt" in steps["quantity"].reason
    assert steps["price"].run


def test_price_reason_mentions_the_agreement():
    assert "signed price agreement" in plan_of(has_agreement=True)["price"].reason


def test_followup_plan_by_decision():
    def steps(decision, reasons, email):
        return {s.name: s.run for s in orchestrator.plan_followup(decision, reasons, email).steps}
    assert steps("hold", ["PRICE_VARIANCE"], True) == {"email_reader": True, "draft_vendor_email": True}
    assert steps("hold", ["PRICE_VARIANCE"], False) == {"email_reader": False, "draft_vendor_email": True}
    assert steps("hold", ["QTY_SHORT"], True) == {"email_reader": False, "draft_vendor_email": True}
    assert steps("escalate", ["DUPLICATE"], True) == {"email_reader": False, "draft_vendor_email": False}
    assert steps("pay", [], False) == {"email_reader": False, "draft_vendor_email": False}


def test_next_step_follows_the_plan_and_never_repeats():
    plan = orchestrator.plan_checks({**FACTS, "grn_exists": False}).model_dump()
    assert orchestrator.next_step(plan, [], "decide") == "duplicate"
    assert orchestrator.next_step(plan, ["duplicate", "vendor_risk"], "decide") == "price"      # quantity is skipped
    assert orchestrator.next_step(plan, ["duplicate", "vendor_risk", "price", "gst"], "decide") == "decide"


def test_plan_model_rejects_duplicates_and_empty_reasons():
    with pytest.raises(ValidationError):
        Plan(phase="checks", steps=[PlanStep(name="gst", run=True, reason="because"), PlanStep(name="gst", run=True, reason="again")])
    with pytest.raises(ValidationError):
        PlanStep(name="gst", run=True, reason="")


# ---- models ----

def test_finding_must_agree_with_itself():
    with pytest.raises(ValidationError):
        Finding(check="gst", passed=True, reasons=["GST_MISMATCH"])
    with pytest.raises(ValidationError):
        Finding(check="gst", passed=False)


def test_result_must_follow_the_policy_table():
    ok = dict(case_id="C", decision="hold", reason_code="QTY_SHORT", amount=10.0, citations=["X"], needs_human=True, trace_id="t")
    Result(**ok)
    for bad in ({"decision": "pay"}, {"needs_human": False}, {"citations": []}):
        with pytest.raises(ValidationError):
            Result(**{**ok, **bad})
    Result(**{**ok, "decision": "pay", "reason_code": "CLEAN_MATCH", "needs_human": True, "amount": 500000.01})   # pay over 5 lakh
    with pytest.raises(ValidationError):
        Result(**{**ok, "decision": "pay", "reason_code": "CLEAN_MATCH", "needs_human": True, "amount": 500000.0})


# ---- ask_agent: validation and at most two retries ----

def insight(**kw):
    return EmailInsight(**{"claims_price_change": False, "cites_agreement_id": None, "contains_instructions": False,
                           "summary": "ok", **kw})


def logger(tmp_path):
    return JsonlCallLogger(tmp_path / "log.jsonl")


def test_a_good_answer_needs_one_call(tmp_path):
    model = FakeModel([insight()])
    assert ask_agent(model, EmailInsight, ["hi"], lambda a: [], {"node": "n"}, logger(tmp_path)).summary == "ok"
    assert model.calls == 1


def test_a_rejected_answer_is_sent_back_with_the_error_and_retried(tmp_path):
    model = FakeModel([insight(summary="  "), insight()])
    ask_agent(model, EmailInsight, ["hi"], lambda a: ["summary is empty"] if not a.summary.strip() else [], {"node": "n"}, logger(tmp_path))
    assert model.calls == 2
    assert "summary is empty" in model.sent[1][-1].content            # the error went back to the model
    assert "validation_failed" in (tmp_path / "log.jsonl").read_text(encoding="utf-8")


def test_gives_up_after_two_retries(tmp_path):
    model = FakeModel([insight()] * 5)
    with pytest.raises(AgentFailed):
        ask_agent(model, EmailInsight, ["hi"], lambda a: ["always wrong"], {"node": "n"}, logger(tmp_path))
    assert model.calls == 3                                           # first try + 2 retries, never more


def test_unparseable_answers_are_retried_too(tmp_path):
    model = FakeModel([OutputParserException("bad json"), None, insight()])
    assert ask_agent(model, EmailInsight, ["hi"], lambda a: [], {"node": "n"}, logger(tmp_path)).summary == "ok"
    assert model.calls == 3


# ---- the two Gemini agents are checked against the data ----

def test_email_insight_cannot_invent_an_agreement_id(tmp_path):
    agreements = [{"agreement_id": "AGR-1"}]
    model = FakeModel([insight(cites_agreement_id="AGR-777"), insight(cites_agreement_id="AGR-1")])
    out = email_reader.run(model, logger(tmp_path), {"case_id": "C"}, "INV-1", "see agreement AGR-1 please", agreements)
    assert model.calls == 2 and out["cites_agreement_id"] == "AGR-1" and out["agreement_on_file"] is True


def test_email_agreement_not_on_file_is_flagged_by_code_not_by_the_model(tmp_path):
    model = FakeModel([insight(cites_agreement_id="AGR-9999")])
    out = email_reader.run(model, logger(tmp_path), {}, "INV-1", "agreement AGR-9999", [])
    assert out["agreement_on_file"] is False


def test_email_reader_failure_returns_none_and_never_raises(tmp_path):
    model = FakeModel([insight(summary="")] * 3)
    assert email_reader.run(model, logger(tmp_path), {}, "INV-1", "text", []) is None


INVOICE = {"invoice_id": "INV-2", "vendor_invoice_no": "N-2", "po_id": "PO-2"}
VENDOR = {"vendor_id": "V-1", "name": "Test Vendor"}
ISSUES = [{"line_id": "INV-2-L1", "item_code": "IT-1", "expected": 6.0, "invoiced": 10.0, "detail": "Invoiced 10, received 6"}]


def good_email(**kw):
    return VendorEmail(**{"subject": "Invoice on hold", "body": "Line INV-2-L1 of INV-2: we expected 6, you invoiced 10. Please send a credit note.",
                          "lines_mentioned": ["INV-2-L1"], "documents_requested": ["credit_note"], **kw})


def test_hold_email_must_name_lines_numbers_and_a_valid_document():
    check = vendor_email.validate_against(INVOICE, ISSUES, ["QTY_SHORT"])
    assert check(good_email()) == []
    assert any("INV-2-L1" in p for p in check(good_email(body="Please fix INV-2.", lines_mentioned=["INV-2-L1"])))
    assert any("number 6" in p for p in check(good_email(body="Line INV-2-L1 of INV-2: you invoiced 10.")))
    assert any("documents_requested" in p for p in check(good_email(documents_requested=["proof_of_delivery"])))
    assert any("lines_mentioned" in p for p in check(good_email(lines_mentioned=[])))


def test_template_email_always_passes_its_own_checks():
    for reasons, issues in ((["QTY_SHORT"], ISSUES), (["MISSING_GRN"], []), (["GST_MISMATCH", "QTY_SHORT"], ISSUES)):
        email = vendor_email.template_email(INVOICE, VENDOR, issues, reasons)
        assert vendor_email.validate_against(INVOICE, issues, reasons)(email) == []


def test_drafter_falls_back_to_the_template_after_three_bad_answers(tmp_path):
    bad = good_email(body="nothing useful")
    model = FakeModel([bad, bad, bad])
    email, source = vendor_email.run(model, logger(tmp_path), {"case_id": "C"}, INVOICE, VENDOR, ISSUES, ["QTY_SHORT"])
    assert source == "template" and model.calls == 3 and "INV-2-L1" in email.body

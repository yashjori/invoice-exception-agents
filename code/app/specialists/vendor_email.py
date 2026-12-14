"""Hold-email drafter (Policy 9.1): tells the vendor which lines, what we expected, what they invoiced, what to send.

Gemini writes it. Our code checks it against the findings. If Gemini cannot get it right, a fixed template is used.
"""
import json
import re

from langchain_core.exceptions import ModelRateLimitError
from langchain_core.messages import HumanMessage, SystemMessage

from app.decide import DOCUMENTS_FOR
from app.llm.agent import AgentFailed, ask_agent
from app.models import VendorEmail

SYSTEM = (
    "You write a short, polite email from Kestrel Auto Components accounts payable to a supplier whose "
    "invoice is on hold. For every affected line say: the line ID, what we expected, what they invoiced. "
    "Then ask for what is needed: credit_note, corrected_invoice or proof_of_delivery. "
    "Use only the numbers and IDs in the JSON. Do not promise payment and do not mention internal approvals."
)

DOCUMENT_WORDS = {"credit_note": "a credit note", "corrected_invoice": "a corrected invoice",
                  "proof_of_delivery": "proof of delivery"}


def _numbers(issue: dict) -> list[str]:
    out = []
    for key in ("expected", "invoiced"):
        v = issue[key]
        if v is not None:
            out.append(str(int(v)) if float(v).is_integer() else f"{v:.2f}")
    return out


def required_in_body(invoice: dict, issues: list[dict], reasons: list[str]) -> list[str]:
    needed = [i["line_id"] for i in issues if i["line_id"] != invoice["invoice_id"]] + [invoice["invoice_id"]]
    if "MISSING_GRN" in reasons:
        needed.append(invoice["po_id"])
    return list(dict.fromkeys(needed))


def validate_against(invoice: dict, issues: list[dict], reasons: list[str]):
    allowed = set().union(*(DOCUMENTS_FOR.get(r, set()) for r in reasons))
    line_ids = {i["line_id"] for i in issues if i["line_id"] != invoice["invoice_id"]}

    def validate(answer: VendorEmail) -> list[str]:
        problems = []
        flat = answer.body.replace(",", "")
        for token in required_in_body(invoice, issues, reasons):
            if token not in answer.body:
                problems.append(f"the body must mention {token}")
        for issue in issues:
            for num in _numbers(issue):
                if not re.search(rf"(?<![\d.]){re.escape(num)}(?![\d])", flat):
                    problems.append(f"the body must state the number {num} (line {issue['line_id']})")
        if set(answer.lines_mentioned) != line_ids:
            problems.append(f"lines_mentioned must be exactly {sorted(line_ids)}")
        if not answer.documents_requested:
            problems.append("documents_requested must not be empty")
        elif not set(answer.documents_requested) <= allowed:
            problems.append(f"documents_requested must be chosen from {sorted(allowed)}")
        return problems
    return validate


def template_email(invoice: dict, vendor: dict, issues: list[dict], reasons: list[str]) -> VendorEmail:
    """Fixed wording, used when Gemini fails. Always passes our own checks."""
    docs = []
    if {"QTY_SHORT", "PRICE_VARIANCE", "GST_MISMATCH"} & set(reasons):
        docs.append("corrected_invoice")
    if "MISSING_GRN" in reasons:
        docs.append("proof_of_delivery")
    lines = [f"- {i['line_id']}: {i['detail']}." for i in issues]
    if "MISSING_GRN" in reasons:
        lines.append(f"- {invoice['po_id']}: we have not recorded a goods receipt for this order.")
    body = (f"Dear {vendor['name']},\n\nInvoice {invoice['vendor_invoice_no']} ({invoice['invoice_id']}) is on hold.\n\n"
            + "\n".join(lines) + "\n\nPlease send " + " and ".join(DOCUMENT_WORDS[d] for d in docs) + ".\n\nAccounts Payable, Kestrel Auto Components")
    return VendorEmail(subject=f"Invoice {invoice['vendor_invoice_no']} on hold", body=body,
                       lines_mentioned=[i["line_id"] for i in issues if i["line_id"] != invoice["invoice_id"]],
                       documents_requested=docs)


def run(model, logger, meta: dict, invoice: dict, vendor: dict, issues: list[dict], reasons: list[str]) -> tuple[VendorEmail, str]:
    """Returns (email, source) with source 'model' or 'template'."""
    data = {"vendor": vendor["name"], "invoice_no": invoice["vendor_invoice_no"], "invoice_id": invoice["invoice_id"],
            "po_id": invoice["po_id"], "reasons": reasons, "issues": issues}
    messages = [SystemMessage(SYSTEM), HumanMessage(json.dumps(data))]
    try:
        email = ask_agent(model, VendorEmail, messages, validate_against(invoice, issues, reasons),
                          {**meta, "node": "draft_vendor_email"}, logger)
        return email, "model"
    except (AgentFailed, ModelRateLimitError) as e:   # a 429 that never cleared: use the fixed template
        logger.event(type="agent_failed", node="draft_vendor_email", case_id=meta.get("case_id"), error=str(e))
        return template_email(invoice, vendor, issues, reasons), "template"

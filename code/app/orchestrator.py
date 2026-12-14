"""The orchestrator: plain rules that build a Plan. Every specialist gets a reason for being called or skipped."""
from app.models import Plan, PlanStep


def plan_checks(facts: dict) -> Plan:
    """Phase 1: which checks to run, from what the intake found."""
    po, grn = facts["po_exists"], facts["grn_exists"]
    steps = [
        PlanStep(name="duplicate", run=True, reason="Every invoice is checked against earlier invoices from the same vendor."),
        PlanStep(name="vendor_risk", run=True,
                 reason=f"Vendor status is {facts['vendor_status']}; the bank-change date must be checked too."),
        PlanStep(name="quantity", run=po and grn,
                 reason="PO and goods receipt both exist, so quantities can be compared." if po and grn
                 else "The PO does not exist, so there is nothing to compare." if not po
                 else "No goods receipt is recorded, so received quantities are unknown."),
        PlanStep(name="price", run=po,
                 reason=("PO exists" + ("; the vendor has a signed price agreement to apply." if facts["has_agreement"]
                                        else "; the vendor has no price agreement, so the PO price is used."))
                 if po else "The PO does not exist, so there is no PO price."),
        PlanStep(name="gst", run=True, reason="GST is checked against the item master, which does not need the PO."),
    ]
    return Plan(phase="checks", steps=steps)


def plan_followup(decision: str, reasons: list[str], has_email: bool) -> Plan:
    """Phase 2: after the decision, what else is needed."""
    read = "PRICE_VARIANCE" in reasons and has_email
    steps = [
        PlanStep(name="email_reader", run=read,
                 reason="Price variance and the vendor sent a covering email: read what it claims." if read
                 else "No price variance, so the email is not needed." if "PRICE_VARIANCE" not in reasons
                 else "The vendor sent no covering email."),
        PlanStep(name="draft_vendor_email", run=decision == "hold",
                 reason="The invoice is on hold, so the vendor must be told what to send (Policy 9.1)." if decision == "hold"
                 else "Escalations are internal and are not shared with the vendor (Policy 9.1)." if decision == "escalate"
                 else "The invoice is paid, so there is nothing to tell the vendor."),
    ]
    return Plan(phase="followup", steps=steps)


def next_step(plan: dict, done: list[str], fallback: str) -> str:
    """The conditional edge: the next planned step that has not run yet, or the fallback node."""
    for step in plan["steps"]:
        if step["run"] and step["name"] not in done:
            return step["name"]
    return fallback

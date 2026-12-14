"""Vendor specialist: blocked vendors (Policy 5.2) and recent bank changes (Policy 5.1)."""
from datetime import date

from app.decide import APPROVAL_LIMIT
from app.models import Finding, LineIssue


def check(invoice: dict, vendor: dict) -> Finding:
    reasons, issues = [], []
    if vendor["status"] == "blocked":
        reasons.append("VENDOR_BLOCKED")
        issues.append(LineIssue(line_id=invoice["invoice_id"], detail=f"Vendor {vendor['vendor_id']} is blocked"))
    changed = vendor["bank_account_changed_on"]
    if changed:
        days = (date.fromisoformat(invoice["invoice_date"]) - date.fromisoformat(changed)).days
        # 0 to 30 days before the invoice date, inclusive (your decision); a later change does not count
        if 0 <= days <= 30 and invoice["total"] > APPROVAL_LIMIT:
            reasons.append("BANK_CHANGE_RISK")
            issues.append(LineIssue(
                line_id=invoice["invoice_id"], invoiced=invoice["total"],
                detail=f"Bank account changed {days} days before the invoice date, and the total is over 5 lakh"))
    return Finding(
        check="vendor_risk", passed=not reasons, reasons=reasons, issues=issues,
        citations=[vendor["vendor_id"]] if reasons else [],
        note="Vendor is active and has no recent bank change." if not reasons else "Vendor risk found.")


def run(state: dict) -> Finding:
    return check(state["invoice"], state["vendor"])

"""Duplicate specialist (Policy 4.1).

A candidate is another invoice from the same vendor with the same total (the tool finds those).
It is a duplicate of ours when it is already in the books (earlier-dated, or already paid)
AND either the invoice numbers match once spaces, dashes, slashes and case are ignored,
or the two dates are within 7 days. We only flag the LATER invoice (your decision Q1).
"""
import re
from datetime import date

from app.models import Finding, LineIssue
from app.tools.data_tools import find_same_vendor_same_total


def normalise(number: str) -> str:
    return re.sub(r"[\s\-/]", "", number).lower()


def check(invoice: dict, candidates: list[dict]) -> Finding:
    mine = date.fromisoformat(invoice["invoice_date"])
    hits = []
    for c in candidates:
        theirs = date.fromisoformat(c["invoice_date"])
        already_in_books = (
            theirs < mine or c["paid_on"] is not None
            or (theirs == mine and c["invoice_id"] < invoice["invoice_id"])  # same day: lower ID came first
        )
        same_number = normalise(c["vendor_invoice_no"]) == normalise(invoice["vendor_invoice_no"])
        close_dates = abs((theirs - mine).days) <= 7
        if already_in_books and (same_number or close_dates):
            why = "same invoice number" if same_number else "dates within 7 days"
            hits.append((c, f"Same vendor and total as {c['invoice_id']} ({c['vendor_invoice_no']}, "
                            f"{c['invoice_date']}): {why}"))
    if not hits:
        return Finding(check="duplicate", passed=True, note="No earlier invoice with the same vendor and total.")
    return Finding(
        check="duplicate", passed=False, reasons=["DUPLICATE"],
        issues=[LineIssue(line_id=invoice["invoice_id"], invoiced=invoice["total"], detail=text) for _, text in hits],
        citations=[c["invoice_id"] for c, _ in hits], note="Suspected duplicate; never pay.")


def run(state: dict) -> Finding:
    candidates = find_same_vendor_same_total.invoke({"invoice_id": state["invoice"]["invoice_id"]})
    return check(state["invoice"], candidates)

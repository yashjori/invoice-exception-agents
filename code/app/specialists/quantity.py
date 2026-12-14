"""Quantity specialist (Policy 3.2): invoiced quantity must not exceed received quantity. No tolerance."""
from app.models import Finding, LineIssue


def check(invoice_lines: list[dict], grn_lines: list[dict]) -> Finding:
    received = {g["po_line_no"]: g["qty_received"] for g in grn_lines}
    issues = []
    for line in invoice_lines:
        got = received.get(line["po_line_no"])
        if got is None:
            issues.append(LineIssue(line_id=line["line_id"], item_code=line["item_code"], invoiced=line["qty"],
                                    detail=f"Invoiced {line['qty']}, but no received quantity is recorded"))
        elif line["qty"] > got:
            issues.append(LineIssue(line_id=line["line_id"], item_code=line["item_code"], expected=got,
                                    invoiced=line["qty"], detail=f"Invoiced {line['qty']}, received {got}"))
    return Finding(check="quantity", passed=not issues, reasons=["QTY_SHORT"] if issues else [], issues=issues,
                   citations=[i.line_id for i in issues],
                   note="Every line is within the received quantity." if not issues else "Invoiced more than received.")


def run(state: dict) -> Finding:
    return check(state["invoice_lines"], state["grn_lines"])

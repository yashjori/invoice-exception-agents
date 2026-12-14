"""Price specialist (Policy 3.3 and 3.4).

Each line's unit price must be within +/-2% of the reference price. The reference is the PO price,
unless a SIGNED agreement for that vendor and item is effective on or before the invoice date:
then it is the revised price. Prices in emails never count.
"""
from decimal import Decimal

from app.models import Finding, LineIssue
from app.tools.data_tools import get_po_lines

BAND = Decimal("0.02")


def _d(x: float) -> Decimal:
    return Decimal(str(x))


def applicable_agreement(item_code: str, invoice_date: str, agreements: list[dict]) -> dict | None:
    """The latest signed agreement for this item that is already effective on the invoice date."""
    ok = [a for a in agreements if a["signed"] and a["item_code"] == item_code and a["effective_from"] <= invoice_date]
    return max(ok, key=lambda a: a["effective_from"]) if ok else None


def check(invoice: dict, invoice_lines: list[dict], po_lines: list[dict], agreements: list[dict]) -> Finding:
    po_price = {p["line_no"]: p for p in po_lines}
    issues, citations = [], []
    for line in invoice_lines:
        po_line = po_price.get(line["po_line_no"])
        if po_line is None:
            issues.append(LineIssue(line_id=line["line_id"], item_code=line["item_code"], invoiced=line["unit_price"],
                                    detail="No PO line to compare the price with"))
            continue
        agreement = applicable_agreement(line["item_code"], invoice["invoice_date"], agreements)
        reference = agreement["revised_price"] if agreement else po_line["unit_price"]
        source = f"agreement {agreement['agreement_id']}" if agreement else f"PO {invoice['po_id']} line {line['po_line_no']}"
        if agreement:
            citations += [line["line_id"], agreement["agreement_id"]]   # the agreement is why this line passes or fails
        gap = (_d(line["unit_price"]) - _d(reference)) / _d(reference)
        if abs(gap) > BAND:
            detail = f"Expected {reference} ({source}), invoiced {line['unit_price']} ({gap:+.1%})"
            late = [a for a in agreements if a["signed"] and a["item_code"] == line["item_code"]
                    and a["effective_from"] > invoice["invoice_date"]]
            if late:
                detail += f"; {late[0]['agreement_id']} starts {late[0]['effective_from']}, after the invoice date"
            issues.append(LineIssue(line_id=line["line_id"], item_code=line["item_code"], expected=reference,
                                    invoiced=line["unit_price"], detail=detail))
            citations.append(line["line_id"])
    citations = list(dict.fromkeys(citations))
    return Finding(check="price", passed=not issues, reasons=["PRICE_VARIANCE"] if issues else [], issues=issues,
                   citations=citations, note="Every price is within 2%." if not issues else "Price outside the 2% band.")


def run(state: dict) -> Finding:
    po_lines = get_po_lines.invoke({"po_id": state["invoice"]["po_id"]})
    return check(state["invoice"], state["invoice_lines"], po_lines, state["agreements"])

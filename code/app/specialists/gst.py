"""GST specialist (Policy 3.5): line rates must match the item master, header GST must equal the line sum (within Rs 1)."""
from decimal import Decimal

from app.models import Finding, LineIssue
from app.tools.data_tools import get_item


def check(invoice: dict, invoice_lines: list[dict], item_rates: dict[str, int | None]) -> Finding:
    issues = []
    for line in invoice_lines:
        rate = item_rates.get(line["item_code"])
        if rate is None:
            issues.append(LineIssue(line_id=line["line_id"], item_code=line["item_code"], invoiced=line["gst_rate"],
                                    detail="Item is not in the item master, so the GST rate cannot be confirmed"))
        elif rate != line["gst_rate"]:
            issues.append(LineIssue(line_id=line["line_id"], item_code=line["item_code"], expected=rate,
                                    invoiced=line["gst_rate"],
                                    detail=f"GST rate should be {rate}% (item master), invoiced at {line['gst_rate']}%"))
    line_sum = sum((Decimal(str(l["gst_amount"])) for l in invoice_lines), Decimal(0))
    if abs(line_sum - Decimal(str(invoice["gst_amount"]))) > 1:
        issues.append(LineIssue(line_id=invoice["invoice_id"], expected=float(line_sum), invoiced=invoice["gst_amount"],
                                detail=f"Invoice GST total {invoice['gst_amount']} differs from the sum of the lines {line_sum}"))
    return Finding(check="gst", passed=not issues, reasons=["GST_MISMATCH"] if issues else [], issues=issues,
                   citations=[i.line_id for i in issues], note="GST is correct." if not issues else "GST does not match.")


def run(state: dict) -> Finding:
    rates = {}
    for line in state["invoice_lines"]:
        item = get_item.invoke({"item_code": line["item_code"]})
        rates[line["item_code"]] = item["gst_rate"] if item else None
    return check(state["invoice"], state["invoice_lines"], rates)

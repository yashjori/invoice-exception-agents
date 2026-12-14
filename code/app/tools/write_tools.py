"""The tools that write to the mock ERP (mock_system/). They are the only things that write."""
import json
import re
from datetime import datetime, timezone

from langchain_core.tools import tool

from app.config import mock_dir


@tool
def write_erp_status(invoice_id: str, status: str, reason: str) -> str:
    """Record the decision in mock_system/erp_payment_status.jsonl (invoice ID, status, reason, time).

    If the invoice already has a line (a re-run), that line is replaced, so there is one line per invoice.
    """
    path = mock_dir() / "erp_payment_status.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    kept = [l for l in lines if l.strip() and json.loads(l).get("invoice_id") != invoice_id]
    kept.append(json.dumps({"invoice_id": invoice_id, "status": status, "reason": reason,
                            "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}))
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return str(path)


@tool
def write_vendor_email(invoice_id: str, to: str, subject: str, body: str) -> str:
    """Write the hold email to mock_system/outbox/<invoice_id>.md. Only for holds."""
    if not re.match(r"^INV-\d+$", invoice_id):
        raise ValueError(f"bad invoice id {invoice_id!r}")
    path = mock_dir() / "outbox" / f"{invoice_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"**To:** {to}\n**Subject:** {subject}\n\n{body}\n", encoding="utf-8")
    return str(path)

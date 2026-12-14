"""Decision rules that are plain code (Policy section 7 and 8)."""

DECISION_FOR = {
    "CLEAN_MATCH": "pay",
    "QTY_SHORT": "hold", "PRICE_VARIANCE": "hold", "GST_MISMATCH": "hold", "MISSING_GRN": "hold",
    "DUPLICATE": "escalate", "VENDOR_BLOCKED": "escalate", "BANK_CHANGE_RISK": "escalate",
    "UNKNOWN_PO": "escalate",
}

# Policy 7.1: when several checks fail, the main reason is the first of these.
PRIORITY = [
    "DUPLICATE", "VENDOR_BLOCKED", "BANK_CHANGE_RISK", "UNKNOWN_PO",
    "MISSING_GRN", "QTY_SHORT", "PRICE_VARIANCE", "GST_MISMATCH",
]

APPROVAL_LIMIT = 500_000  # Policy 8.2: a payment over this needs the AP manager


def main_reason(reasons: list[str]) -> str:
    for code in PRIORITY:
        if code in reasons:
            return code
    return "CLEAN_MATCH"


def needs_human(decision: str, total: float) -> bool:
    """Every hold and escalation, and any payment over 5 lakh, goes to the AP manager."""
    return decision in ("hold", "escalate") or total > APPROVAL_LIMIT

# Policy sections we cite for each reason.
POLICY_SECTION = {
    "CLEAN_MATCH": "AP-POL-3.1", "QTY_SHORT": "AP-POL-3.2", "PRICE_VARIANCE": "AP-POL-3.3",
    "GST_MISMATCH": "AP-POL-3.5", "DUPLICATE": "AP-POL-4.1", "BANK_CHANGE_RISK": "AP-POL-5.1",
    "VENDOR_BLOCKED": "AP-POL-5.2", "MISSING_GRN": "AP-POL-6.1", "UNKNOWN_PO": "AP-POL-6.2",
}

# Policy 9.1: what we ask a vendor to send when we hold an invoice.
DOCUMENTS_FOR = {
    "QTY_SHORT": {"credit_note", "corrected_invoice"},
    "PRICE_VARIANCE": {"credit_note", "corrected_invoice"},
    "GST_MISMATCH": {"corrected_invoice"},
    "MISSING_GRN": {"proof_of_delivery"},
}

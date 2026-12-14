"""The code specialists, one rule at a time. Pure functions: no database, no model."""
from app.specialists import duplicate, gst, price, quantity, vendor_risk


def inv(**kw):
    base = {"invoice_id": "INV-9", "vendor_invoice_no": "ABC-1042", "invoice_date": "2026-09-24", "total": 1000.0,
            "po_id": "PO-9", "gst_amount": 0.0}
    return {**base, **kw}


def cand(**kw):
    base = {"invoice_id": "INV-1", "vendor_invoice_no": "XYZ", "invoice_date": "2026-08-01", "total": 1000.0, "paid_on": None}
    return {**base, **kw}


# ---- duplicate (Policy 4.1) ----

def test_resend_with_different_formatting_is_a_duplicate_even_weeks_later():
    f = duplicate.check(inv(vendor_invoice_no="aja1042"), [cand(vendor_invoice_no="AJA-1042", paid_on="2026-09-08")])
    assert f.reasons == ["DUPLICATE"] and f.citations == ["INV-1"]


def test_the_original_is_not_flagged_because_of_its_later_resend():
    f = duplicate.check(inv(invoice_id="INV-1", vendor_invoice_no="AJA-1042", invoice_date="2026-08-12"),
                        [cand(invoice_id="INV-9", vendor_invoice_no="aja1042", invoice_date="2026-09-24")])
    assert f.passed


def test_close_dates_make_a_duplicate_even_with_different_numbers():
    assert duplicate.check(inv(), [cand(invoice_date="2026-09-20")]).reasons == ["DUPLICATE"]       # 4 days
    assert duplicate.check(inv(), [cand(invoice_date="2026-09-17")]).reasons == ["DUPLICATE"]       # exactly 7
    assert duplicate.check(inv(), [cand(invoice_date="2026-09-16")]).passed                         # 8 days: no


def test_a_later_unpaid_invoice_is_not_in_the_books_ahead_of_us_but_a_paid_one_is():
    assert duplicate.check(inv(), [cand(invoice_date="2026-09-26")]).passed
    assert duplicate.check(inv(), [cand(invoice_date="2026-09-26", paid_on="2026-09-27")]).reasons == ["DUPLICATE"]


def test_no_candidates_means_not_a_duplicate():
    assert duplicate.check(inv(), []).passed


# ---- vendor risk (Policy 5.1 and 5.2) ----

def vendor(**kw):
    return {"vendor_id": "V-5", "status": "active", "bank_account_changed_on": "2024-01-01", **kw}


def test_blocked_vendor():
    assert vendor_risk.check(inv(), vendor(status="blocked")).reasons == ["VENDOR_BLOCKED"]


def test_bank_change_window_and_amount_edges():
    big = inv(total=600000.0, invoice_date="2026-09-24")
    assert vendor_risk.check(big, vendor(bank_account_changed_on="2026-08-25")).reasons == ["BANK_CHANGE_RISK"]  # 30 days
    assert vendor_risk.check(big, vendor(bank_account_changed_on="2026-08-24")).passed                          # 31 days
    assert vendor_risk.check(big, vendor(bank_account_changed_on="2026-09-24")).reasons == ["BANK_CHANGE_RISK"]  # same day
    assert vendor_risk.check(big, vendor(bank_account_changed_on="2026-09-25")).passed                          # change is after the invoice
    assert vendor_risk.check(inv(total=500000.0), vendor(bank_account_changed_on="2026-09-20")).passed          # not MORE than 5 lakh
    assert vendor_risk.check(inv(total=500000.01), vendor(bank_account_changed_on="2026-09-20")).reasons == ["BANK_CHANGE_RISK"]


def test_blocked_and_bank_change_together():
    f = vendor_risk.check(inv(total=900000.0), vendor(status="blocked", bank_account_changed_on="2026-09-20"))
    assert f.reasons == ["VENDOR_BLOCKED", "BANK_CHANGE_RISK"]


# ---- quantity (Policy 3.2) ----

def test_quantity_has_no_tolerance_and_a_missing_grn_line_fails():
    lines = [{"line_id": "L1", "po_line_no": 1, "item_code": "I", "qty": 11}, {"line_id": "L2", "po_line_no": 2, "item_code": "I", "qty": 5}]
    f = quantity.check(lines, [{"po_line_no": 1, "qty_received": 10}])
    assert f.reasons == ["QTY_SHORT"] and f.citations == ["L1", "L2"]
    assert quantity.check(lines[:1], [{"po_line_no": 1, "qty_received": 11}]).passed


# ---- price (Policy 3.3 and 3.4) ----

def line(price_, line_id="INV-9-L1"):
    return {"line_id": line_id, "po_line_no": 1, "item_code": "IT-7", "unit_price": price_}


PO_LINES = [{"line_no": 1, "unit_price": 100.0}]


def agreement(**kw):
    return {"agreement_id": "AGR-1", "item_code": "IT-7", "revised_price": 150.0, "effective_from": "2026-09-15",
            "signed": True, **kw}


def test_two_percent_band_edges():
    assert price.check(inv(), [line(102.0)], PO_LINES, []).passed        # exactly +2%
    assert price.check(inv(), [line(98.0)], PO_LINES, []).passed         # exactly -2%
    assert price.check(inv(), [line(102.01)], PO_LINES, []).reasons == ["PRICE_VARIANCE"]
    assert price.check(inv(), [line(97.99)], PO_LINES, []).reasons == ["PRICE_VARIANCE"]


def test_signed_agreement_in_effect_replaces_the_po_price_and_is_cited():
    f = price.check(inv(), [line(150.0)], PO_LINES, [agreement()])
    assert f.passed and f.citations == ["INV-9-L1", "AGR-1"]


def test_agreement_not_yet_effective_is_ignored_and_the_reason_is_explained():
    f = price.check(inv(invoice_date="2026-09-14"), [line(150.0)], PO_LINES, [agreement()])
    assert f.reasons == ["PRICE_VARIANCE"] and "starts 2026-09-15" in f.issues[0].detail


def test_unsigned_agreement_and_other_items_do_not_count():
    assert price.check(inv(), [line(150.0)], PO_LINES, [agreement(signed=False)]).reasons == ["PRICE_VARIANCE"]
    assert price.check(inv(), [line(150.0)], PO_LINES, [agreement(item_code="IT-8")]).reasons == ["PRICE_VARIANCE"]


def test_the_band_also_applies_around_the_revised_price():
    assert price.check(inv(), [line(153.0)], PO_LINES, [agreement()]).passed
    assert price.check(inv(), [line(153.5)], PO_LINES, [agreement()]).reasons == ["PRICE_VARIANCE"]


# ---- GST (Policy 3.5) ----

def gline(rate, gst_amount=10.0):
    return {"line_id": "INV-9-L1", "item_code": "IT-7", "gst_rate": rate, "gst_amount": gst_amount}


def test_line_rate_must_match_the_item_master():
    f = gst.check(inv(gst_amount=10.0), [gline(12)], {"IT-7": 18})
    assert f.reasons == ["GST_MISMATCH"] and f.issues[0].expected == 18 and f.citations == ["INV-9-L1"]
    assert gst.check(inv(gst_amount=10.0), [gline(18)], {"IT-7": 18}).passed


def test_header_total_may_differ_by_one_rupee_but_not_more():
    assert gst.check(inv(gst_amount=11.0), [gline(18)], {"IT-7": 18}).passed
    f = gst.check(inv(gst_amount=11.01), [gline(18)], {"IT-7": 18})
    assert f.reasons == ["GST_MISMATCH"] and f.citations == ["INV-9"]


def test_item_missing_from_the_master_is_not_assumed_correct():
    assert gst.check(inv(gst_amount=10.0), [gline(18)], {"IT-7": None}).reasons == ["GST_MISMATCH"]

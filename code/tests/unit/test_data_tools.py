from app.tools.data_tools import (
    find_same_vendor_same_total, get_agreements, get_grn, get_grn_lines, get_invoice,
    get_invoice_lines, get_item, get_po, get_po_lines, get_vendor, get_vendor_email,
)


def test_invoice_and_lines(pack):
    assert get_invoice.invoke({"invoice_id": "INV-1"})["total"] == 1000.0
    assert [l["line_id"] for l in get_invoice_lines.invoke({"invoice_id": "INV-1"})] == ["INV-1-L1"]


def test_missing_records_come_back_empty_not_invented(pack):
    assert get_invoice.invoke({"invoice_id": "INV-404"}) is None
    assert get_po.invoke({"po_id": "PO-999"}) is None
    assert get_grn.invoke({"po_id": "PO-3"}) is None
    assert get_grn_lines.invoke({"grn_id": "GRN-404"}) == []
    assert get_vendor.invoke({"vendor_id": "V-404"}) is None
    assert get_item.invoke({"item_code": "IT-404"}) is None


def test_po_grn_vendor_item(pack):
    assert get_po_lines.invoke({"po_id": "PO-2"})[0]["qty"] == 10
    grn = get_grn.invoke({"po_id": "PO-2"})
    assert grn["grn_id"] == "GRN-2"
    assert get_grn_lines.invoke({"grn_id": "GRN-2"})[0]["qty_received"] == 6
    assert get_vendor.invoke({"vendor_id": "V-1"})["status"] == "active"
    assert get_item.invoke({"item_code": "IT-1"})["gst_rate"] == 18


def test_same_vendor_same_total_lists_others_with_paid_date(pack):
    rows = find_same_vendor_same_total.invoke({"invoice_id": "INV-5"})
    ids = {r["invoice_id"]: r["paid_on"] for r in rows}
    assert ids["INV-1"] == "2026-09-30"            # paid
    assert "INV-5" not in ids                       # never itself


def test_agreements_parsed(pack):
    (row,) = get_agreements.invoke({"vendor_id": "V-1"})
    assert row == {"agreement_id": "AGR-3107", "item_code": "IT-2017", "revised_price": 1627.89,
                   "effective_from": "2026-09-15", "signed": True}
    assert get_agreements.invoke({"vendor_id": "V-2"}) == []


def test_vendor_email(pack):
    assert "invoice attached" in get_vendor_email.invoke({"invoice_id": "INV-1"})
    assert get_vendor_email.invoke({"invoice_id": "INV-2"}) is None


def test_tools_refuse_paths_that_are_not_ids(pack):
    assert get_vendor_email.invoke({"invoice_id": "../../data/ap"}) is None
    assert get_agreements.invoke({"vendor_id": "../x"}) == []


def test_database_is_read_only(pack):
    import sqlite3
    import pytest
    from app.tools.data_tools import _query
    with pytest.raises(sqlite3.OperationalError):
        _query("DELETE FROM invoices")

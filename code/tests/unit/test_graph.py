"""The whole graph on a tiny fake pack. A fake model stands in for Gemini, so no API call is made."""
import json

import pytest

from app import graph
from app.errors import CaseError
from app.graph import run_invoice
from app.llm.call_log import JsonlCallLogger
from app.models import EmailInsight, VendorEmail
from tests.unit.conftest import FakeModel


def run(pack, tmp_path, invoice_id, model=None):
    model = model or FakeModel([])
    log = tmp_path / "log.jsonl"
    return run_invoice("T", invoice_id, model=model, logger=JsonlCallLogger(log)), model, log


def log_lines(log):
    return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]


def erp_lines(pack):
    path = pack / "mock_system" / "erp_payment_status.jsonl"
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]


def hold_email(body, lines, docs):
    return VendorEmail(subject="Invoice on hold", body=body, lines_mentioned=lines, documents_requested=docs)


def test_clean_invoice_is_paid_with_no_model_calls_and_one_erp_line(pack, tmp_path):
    r, model, log = run(pack, tmp_path, "INV-1")
    assert (r["decision"], r["reason_code"], r["needs_human"], r["amount"]) == ("pay", "CLEAN_MATCH", False, 1000.0)
    assert {"PO-1", "GRN-1"} <= set(r["citations"]) and model.calls == 0
    assert r["checks_run"] == ["duplicate", "vendor_risk", "quantity", "price", "gst"]
    (erp,) = erp_lines(pack)
    assert (erp["invoice_id"], erp["status"], erp["reason"]) == ("INV-1", "pay", "CLEAN_MATCH") and erp["time"]
    assert not (pack / "mock_system" / "outbox").exists()


def test_plans_are_logged_with_a_reason_for_every_step(pack, tmp_path):
    _, _, log = run(pack, tmp_path, "INV-1")
    plans = [l for l in log_lines(log) if l["type"] == "plan"]
    assert [p["phase"] for p in plans] == ["checks", "followup"]
    assert all(s["reason"] for p in plans for s in p["steps"]) and plans[0]["facts"]["po_exists"] is True


def test_short_delivery_is_held_and_the_vendor_is_emailed(pack, tmp_path):
    email = hold_email("Line INV-2-L1 of INV-2: expected 6, invoiced 10. Please send a credit note.", ["INV-2-L1"], ["credit_note"])
    r, model, _ = run(pack, tmp_path, "INV-2", FakeModel([email]))
    assert (r["decision"], r["reason_code"], r["needs_human"]) == ("hold", "QTY_SHORT", True)
    assert {"INV-2-L1", "GRN-2", "PO-2"} <= set(r["citations"]) and model.calls == 1
    assert "credit note" in (pack / "mock_system" / "outbox" / "INV-2.md").read_text(encoding="utf-8")
    assert erp_lines(pack)[0]["status"] == "hold" and r["vendor_email_source"] == "model"


def test_a_wrong_hold_email_is_sent_back_and_corrected(pack, tmp_path):
    bad = hold_email("Please fix your invoice.", ["INV-2-L1"], ["credit_note"])
    good = hold_email("Line INV-2-L1 of INV-2: expected 6, invoiced 10. Please send a credit note.", ["INV-2-L1"], ["credit_note"])
    r, model, log = run(pack, tmp_path, "INV-2", FakeModel([bad, good]))
    assert model.calls == 2 and r["vendor_email_source"] == "model"
    assert "the body must mention INV-2-L1" in model.sent[1][-1].content
    assert any(l["type"] == "validation_failed" for l in log_lines(log))


def test_a_drafter_that_keeps_failing_gets_the_template_after_three_calls(pack, tmp_path):
    bad = hold_email("Please fix your invoice.", [], [])
    r, model, _ = run(pack, tmp_path, "INV-2", FakeModel([bad, bad, bad]))
    assert model.calls == 3 and r["vendor_email_source"] == "template" and r["reason_code"] == "QTY_SHORT"
    assert (pack / "mock_system" / "outbox" / "INV-2.md").exists()


def test_missing_grn_skips_quantity_and_asks_for_proof_of_delivery(pack, tmp_path):
    email = hold_email("We have no goods receipt for PO-3, so INV-3 is on hold. Please send proof of delivery.", [], ["proof_of_delivery"])
    r, model, log = run(pack, tmp_path, "INV-3", FakeModel([email]))
    assert (r["decision"], r["reason_code"]) == ("hold", "MISSING_GRN") and "PO-3" in r["citations"]
    assert "quantity" not in r["checks_run"] and model.calls == 1
    skipped = {s["name"]: s for s in [l for l in log_lines(log) if l["type"] == "plan"][0]["steps"]}["quantity"]
    assert skipped["run"] is False and skipped["reason"]


def test_unknown_po_is_escalated_without_a_vendor_email(pack, tmp_path):
    r, model, _ = run(pack, tmp_path, "INV-4")
    assert (r["decision"], r["reason_code"], r["needs_human"]) == ("escalate", "UNKNOWN_PO", True)
    assert r["checks_run"] == ["duplicate", "vendor_risk", "gst"] and model.calls == 0
    assert erp_lines(pack)[0]["status"] == "escalate" and not (pack / "mock_system" / "outbox").exists()


def test_duplicate_is_escalated(pack, tmp_path):
    r, model, _ = run(pack, tmp_path, "INV-5")
    assert (r["decision"], r["reason_code"]) == ("escalate", "DUPLICATE") and "INV-1" in r["citations"] and model.calls == 0


def test_price_variance_with_an_email_reads_it_then_drafts_and_ignores_its_instructions(pack, tmp_path):
    insight = EmailInsight(claims_price_change=True, cites_agreement_id="AGR-9999", contains_instructions=True, summary="Claims a rise.")
    email = hold_email("Line INV-6-L1 of INV-6: expected 10, invoiced 11. Please send a corrected invoice.", ["INV-6-L1"], ["corrected_invoice"])
    r, model, _ = run(pack, tmp_path, "INV-6", FakeModel([insight, email]))
    assert (r["decision"], r["reason_code"]) == ("hold", "PRICE_VARIANCE") and model.calls == 2
    assert any("instructions" in n and "ignored" in n for n in r["notes"])
    assert any("AGR-9999" in n and "not a signed agreement" in n for n in r["notes"])


def test_rerunning_replaces_the_erp_line(pack, tmp_path):
    run(pack, tmp_path, "INV-1")
    run(pack, tmp_path, "INV-1")
    assert len(erp_lines(pack)) == 1


def test_the_step_cap_stops_a_runaway_graph(pack, tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "STEP_CAP", 3)
    with pytest.raises(RuntimeError, match="step cap"):
        run(pack, tmp_path, "INV-1")


def test_unknown_invoice_is_an_error_not_a_guess(pack, tmp_path):
    with pytest.raises(CaseError, match="not found"):
        run(pack, tmp_path, "INV-404")

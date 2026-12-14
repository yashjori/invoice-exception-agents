"""Things going wrong: every run must end cleanly and never record a wrong 'pay'.

Fake models and broken tools only, so no quota is spent. 'Ends cleanly' means one of two things:
  * the run finishes with the right decision (sometimes using the fixed template email), or
  * it stops with a clear error and writes NOTHING to mock_system (no ERP line, no outbox file).
"""
import json
import shutil
import sqlite3
import time

import pytest
from langchain_core.exceptions import ModelRateLimitError, OutputParserException
from pydantic import ValidationError

from app import graph
from app.config import REPO_DIR
from app.errors import CaseError
from app.evaluate import run_eval
from app.graph import run_invoice
from app.llm.call_log import JsonlCallLogger
from app.llm.retry import DailyQuotaExhausted
from app.models import EmailInsight, VendorEmail
from app.runner import execute_run
from app.tools import data_tools
from tests.unit.conftest import FakeModel

DAILY = "429 RESOURCE_EXHAUSTED: quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier"
MINUTE = "429 RESOURCE_EXHAUSTED: quotaId GenerateRequestsPerMinutePerProjectPerModel-FreeTier"

GOOD_QTY_EMAIL = VendorEmail(
    subject="Invoice on hold",
    body="Line INV-2-L1 of INV-2: we expected 6 and you invoiced 10. Please send a credit note.",
    lines_mentioned=["INV-2-L1"], documents_requested=["credit_note"])
GOOD_PRICE_EMAIL = VendorEmail(
    subject="Invoice on hold",
    body="Line INV-6-L1 of INV-6: we expected 10 and you invoiced 11. Please send a corrected invoice.",
    lines_mentioned=["INV-6-L1"], documents_requested=["corrected_invoice"])
INSIGHT = EmailInsight(claims_price_change=True, cites_agreement_id=None, contains_instructions=False, summary="Claims a rise.")


def run(pack, tmp_path, invoice_id, answers=()):
    model = FakeModel(list(answers))
    result = run_invoice("T", invoice_id, model=model, logger=JsonlCallLogger(tmp_path / "log.jsonl"))
    return result, model


def run_fails(pack, tmp_path, invoice_id, answers=(), error=CaseError):
    model = FakeModel(list(answers))
    with pytest.raises(error) as info:
        run_invoice("T", invoice_id, model=model, logger=JsonlCallLogger(tmp_path / "log.jsonl"))
    return info.value, model


def erp(pack):
    path = pack / "mock_system" / "erp_payment_status.jsonl"
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def nothing_written(pack):
    return not (pack / "mock_system").exists() or not any((pack / "mock_system").rglob("*.*"))


@pytest.fixture
def no_sleep(monkeypatch):
    """Record backoff waits instead of sleeping."""
    waits = []
    monkeypatch.setattr(time, "sleep", waits.append)
    return waits


def validation_error():
    try:
        VendorEmail.model_validate({})
    except ValidationError as e:
        return e


# ---------------------------------------------------------------- 1. a missing invoice

def test_missing_invoice_stops_with_a_clear_error_and_writes_nothing(pack, tmp_path):
    error, model = run_fails(pack, tmp_path, "INV-404")
    assert "INV-404" in str(error) and "not found" in str(error)
    assert model.calls == 0 and nothing_written(pack)


def test_missing_invoice_on_the_command_line_prints_an_error_and_writes_no_result(pack, tmp_path):
    case = tmp_path / "case.json"
    case.write_text(json.dumps({"case_id": "C", "input": {"invoice_id": "INV-404"}}), encoding="utf-8")
    lines = []
    code = execute_run(case, tmp_path / "out" / "r.json",
                       lambda c, auto_approve: run_invoice(c["case_id"], c["input"]["invoice_id"], model=FakeModel([]),
                                                           logger=JsonlCallLogger(tmp_path / "log.jsonl")), lines.append)
    assert code == 1 and lines[0].startswith("error:") and "INV-404" in lines[0]
    assert not (tmp_path / "out").exists() and nothing_written(pack)


# ---------------------------------------------------------------- 2. a missing goods receipt

def test_missing_grn_is_a_hold_never_a_pay(pack, tmp_path):
    email = VendorEmail(subject="On hold", body="INV-3 against PO-3 is on hold: we have no goods receipt. Please send proof of delivery.",
                        lines_mentioned=[], documents_requested=["proof_of_delivery"])
    result, _ = run(pack, tmp_path, "INV-3", [email])
    assert (result["decision"], result["reason_code"]) == ("hold", "MISSING_GRN")
    assert [e["status"] for e in erp(pack)] == ["hold"]


def test_a_receipt_with_no_lines_does_not_count_as_received_goods(pack, tmp_path):
    email = VendorEmail(subject="On hold", body="Line INV-7-L1 of INV-7: no received quantity is recorded, you invoiced 10. Please send a credit note.",
                        lines_mentioned=["INV-7-L1"], documents_requested=["credit_note"])
    result, _ = run(pack, tmp_path, "INV-7", [email])
    assert (result["decision"], result["reason_code"]) == ("hold", "QTY_SHORT") and "INV-7-L1" in result["citations"]


def test_missing_grn_with_a_useless_drafter_still_ends_as_a_hold_with_the_template(pack, tmp_path):
    result, model = run(pack, tmp_path, "INV-3", [None, "not an email", OutputParserException("bad json")])
    assert (result["decision"], result["reason_code"], result["vendor_email_source"]) == ("hold", "MISSING_GRN", "template")
    assert model.calls == 3 and "PO-3" in (pack / "mock_system" / "outbox" / "INV-3.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 3. a failing tool

FAILING_QUERIES = ["FROM invoices WHERE", "FROM invoice_lines", "FROM purchase_orders", "FROM po_lines", "FROM goods_receipts",
                   "FROM grn_lines", "FROM vendors", "FROM items", "FROM invoices me"]


@pytest.mark.parametrize("marker", FAILING_QUERIES)
def test_a_failing_database_tool_stops_the_run_it_never_pays_by_default(pack, tmp_path, monkeypatch, marker):
    real = data_tools._query

    def flaky(sql, params=()):
        if marker in sql:
            raise sqlite3.OperationalError("database is locked")
        return real(sql, params)
    monkeypatch.setattr(data_tools, "_query", flaky)
    error, model = run_fails(pack, tmp_path, "INV-1")          # INV-1 is clean: it WOULD be paid if the failure were ignored
    assert "INV-1" in str(error) and "database is locked" in str(error)
    assert model.calls == 0 and nothing_written(pack)


class BrokenTool:
    def invoke(self, args):
        raise OSError("disk read error")


@pytest.mark.parametrize("name", ["get_agreements", "get_vendor_email"])
def test_a_failing_file_tool_stops_the_run(pack, tmp_path, monkeypatch, name):
    monkeypatch.setattr(graph, name, BrokenTool())
    error, _ = run_fails(pack, tmp_path, "INV-1")
    assert "disk read error" in str(error) and nothing_written(pack)


def test_a_failing_writer_leaves_no_erp_line(pack, tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "write_vendor_email", BrokenTool())
    error, _ = run_fails(pack, tmp_path, "INV-2", [GOOD_QTY_EMAIL])
    assert "disk read error" in str(error) and erp(pack) == []          # the ERP line is written last


def test_a_failing_erp_writer_is_an_error_not_a_silent_success(pack, tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "write_erp_status", BrokenTool())
    run_fails(pack, tmp_path, "INV-1")


# ---------------------------------------------------------------- 4. an invalid structured reply

@pytest.mark.parametrize("bad", [None, "plain text, not a VendorEmail", {"subject": "x"}, OutputParserException("bad json"), validation_error()])
def test_an_invalid_reply_is_retried_twice_then_the_template_is_used(pack, tmp_path, bad):
    result, model = run(pack, tmp_path, "INV-2", [bad, bad, bad])
    assert model.calls == 3                                             # first try + two retries, never more
    assert (result["decision"], result["reason_code"], result["vendor_email_source"]) == ("hold", "QTY_SHORT", "template")
    assert [e["status"] for e in erp(pack)] == ["hold"] and (pack / "mock_system" / "outbox" / "INV-2.md").exists()


def test_a_reply_that_parses_but_breaks_our_checks_is_also_rejected(pack, tmp_path):
    wrong = VendorEmail(subject="s", body="We will pay this invoice.", lines_mentioned=[], documents_requested=[])
    result, model = run(pack, tmp_path, "INV-2", [wrong, wrong, wrong])
    assert model.calls == 3 and result["vendor_email_source"] == "template" and result["decision"] == "hold"


def test_both_agents_failing_on_a_price_hold_still_ends_as_a_hold(pack, tmp_path):
    empty = EmailInsight(claims_price_change=False, cites_agreement_id=None, contains_instructions=False, summary=" ")
    result, model = run(pack, tmp_path, "INV-6", [empty] * 3 + [None] * 3)
    assert model.calls == 6 and (result["decision"], result["reason_code"]) == ("hold", "PRICE_VARIANCE")
    assert result["vendor_email_source"] == "template" and result["notes"] == []


def test_an_unexpected_model_error_stops_the_run_cleanly(pack, tmp_path):
    error, model = run_fails(pack, tmp_path, "INV-2", [RuntimeError("500 internal error")])
    assert "500 internal error" in str(error) and model.calls == 1 and nothing_written(pack)


# ---------------------------------------------------------------- 5. a Gemini 429 (per minute)

def test_a_429_is_retried_with_growing_waits_then_succeeds(pack, tmp_path, no_sleep):
    result, model = run(pack, tmp_path, "INV-2", [ModelRateLimitError(MINUTE), ModelRateLimitError(MINUTE), GOOD_QTY_EMAIL])
    assert model.calls == 3 and result["vendor_email_source"] == "model" and result["decision"] == "hold"
    assert len(no_sleep) == 2 and 2 <= no_sleep[0] < 2.6 and 4 <= no_sleep[1] < 4.6


def test_a_429_that_never_clears_falls_back_to_the_template(pack, tmp_path, no_sleep):
    result, model = run(pack, tmp_path, "INV-2", [ModelRateLimitError(MINUTE)] * 4)
    assert model.calls == 4 and len(no_sleep) == 3                      # 4 attempts, 3 waits
    assert (result["decision"], result["reason_code"], result["vendor_email_source"]) == ("hold", "QTY_SHORT", "template")
    assert [e["status"] for e in erp(pack)] == ["hold"]


def test_429s_on_both_agents_of_a_price_hold_still_end_as_a_hold(pack, tmp_path, no_sleep):
    result, model = run(pack, tmp_path, "INV-6", [ModelRateLimitError(MINUTE)] * 8)
    assert model.calls == 8 and (result["decision"], result["reason_code"]) == ("hold", "PRICE_VARIANCE")


def test_a_429_does_not_touch_an_invoice_that_needs_no_model(pack, tmp_path, no_sleep):
    result, model = run(pack, tmp_path, "INV-1", [ModelRateLimitError(MINUTE)] * 4)
    assert model.calls == 0 and result["decision"] == "pay" and no_sleep == []


# ---------------------------------------------------------------- 6. the daily quota is used up

def test_daily_quota_stops_at_once_without_retries_and_writes_nothing(pack, tmp_path, no_sleep):
    error, model = run_fails(pack, tmp_path, "INV-2", [ModelRateLimitError(DAILY), GOOD_QTY_EMAIL], error=DailyQuotaExhausted)
    assert model.calls == 1 and no_sleep == [] and nothing_written(pack)


def test_daily_quota_on_the_email_reader_also_stops_the_run(pack, tmp_path, no_sleep):
    error, model = run_fails(pack, tmp_path, "INV-6", [ModelRateLimitError(DAILY)], error=DailyQuotaExhausted)
    assert model.calls == 1 and nothing_written(pack)


def test_daily_quota_on_the_command_line_gives_a_clear_message_and_exit_code_2(pack, tmp_path, no_sleep):
    case = tmp_path / "case.json"
    case.write_text(json.dumps({"case_id": "C", "input": {"invoice_id": "INV-2"}}), encoding="utf-8")
    model = FakeModel([ModelRateLimitError(DAILY)])
    lines = []
    code = execute_run(case, tmp_path / "out" / "r.json",
                       lambda c, auto_approve: run_invoice(c["case_id"], c["input"]["invoice_id"], model=model,
                                                           logger=JsonlCallLogger(tmp_path / "log.jsonl")), lines.append)
    assert code == 2 and "daily" in lines[0].lower() and "midnight Pacific" in lines[0]
    assert not (tmp_path / "out").exists() and nothing_written(pack)


def test_eval_stops_on_the_daily_quota_and_does_not_try_later_cases(pack, tmp_path, no_sleep):
    shutil.copytree(REPO_DIR / "schema", pack / "schema")
    cases, expected = tmp_path / "cases", tmp_path / "expected"
    cases.mkdir(), expected.mkdir()
    for case_id, invoice in (("C1", "INV-1"), ("C2", "INV-2"), ("C3", "INV-3")):
        (cases / f"{case_id}.json").write_text(json.dumps({"case_id": case_id, "input": {"invoice_id": invoice}}), encoding="utf-8")
        (expected / f"{case_id}.json").write_text(json.dumps({
            "case_id": case_id, "decision": "pay", "reason_code": ["CLEAN_MATCH"], "amount": {"value": 1000.0, "tolerance": 1.0},
            "must_cite": [], "needs_human": False}), encoding="utf-8")
    model = FakeModel([ModelRateLimitError(DAILY)])
    logger = JsonlCallLogger(tmp_path / "log.jsonl")
    lines = []
    code = run_eval(cases, lambda c, auto_approve: run_invoice(c["case_id"], c["input"]["invoice_id"], model=model, logger=logger),
                    tmp_path / "out", tmp_path / "tests" / "score.json", logger, lines.append)
    text = "\n".join(lines)
    assert code == 2 and "STOPPED" in text and "C1  PASS" in text and "C3" not in text
    assert [e["invoice_id"] for e in erp(pack)] == ["INV-1"]            # C1 was finished; C2 wrote nothing; C3 never started
    assert model.calls == 1 and not (tmp_path / "tests" / "score.json").exists()


# ---------------------------------------------------------------- the fallback never changes the decision

FIXED = ["decision", "reason_code", "needs_human", "amount", "citations", "other_reasons", "lines", "checks_run"]


@pytest.mark.parametrize("invoice_id, good_answers, bad_answers", [
    ("INV-2", [GOOD_QTY_EMAIL], [ModelRateLimitError(MINUTE)] * 4),
    ("INV-2", [GOOD_QTY_EMAIL], [None] * 3),
    ("INV-6", [INSIGHT, GOOD_PRICE_EMAIL], [ModelRateLimitError(MINUTE)] * 8),
    ("INV-6", [INSIGHT, GOOD_PRICE_EMAIL], [None] * 6),
])
def test_the_template_fallback_never_changes_the_decision(pack, tmp_path, no_sleep, invoice_id, good_answers, bad_answers):
    good, _ = run(pack, tmp_path, invoice_id, good_answers)
    bad, _ = run(pack, tmp_path, invoice_id, bad_answers)
    assert good["vendor_email_source"] == "model" and bad["vendor_email_source"] == "template"
    assert {k: good[k] for k in FIXED} == {k: bad[k] for k in FIXED}

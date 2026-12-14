import json

import pytest
from langchain_core.exceptions import ModelRateLimitError

from app.config import REPO_DIR
from app.evaluate import run_eval
from app.llm import pacing
from app.llm.call_log import JsonlCallLogger
from app.llm.pacing import Pacer
from app.llm.retry import DailyQuotaExhausted, invoke_with_backoff, is_daily_quota
from app.scoring import numbers_in, score_case, score_details


@pytest.fixture(autouse=True)
def real_schema(monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(REPO_DIR))      # the scorer reads schema/result.schema.json from the real pack


GOOD = {"case_id": "C", "decision": "hold", "reason_code": "QTY_SHORT", "amount": 100.0, "citations": ["INV-1-L2", "GRN-1"],
        "needs_human": True, "trace_id": "t"}
EXPECTED = {"case_id": "C", "decision": "hold", "reason_code": ["QTY_SHORT"], "amount": {"value": 100.5, "tolerance": 1.0},
            "must_cite": ["INV-1-L2", "GRN-1"], "needs_human": True}


# ---- scoring ----

def test_a_fully_correct_result_scores_one():
    assert score_details(GOOD, EXPECTED) == (1.0, [])


@pytest.mark.parametrize("change, field", [
    ({"decision": "pay"}, "decision"), ({"reason_code": "GST_MISMATCH"}, "reason_code"), ({"amount": 102.0}, "amount"),
    ({"citations": ["GRN-1"]}, "must_cite"), ({"needs_human": False}, "needs_human")])
def test_each_wrong_field_costs_one_check(change, field):
    score, failures = score_details({**GOOD, **change}, EXPECTED)
    assert score == pytest.approx(4 / 5) and len(failures) == 1 and failures[0].startswith(field)


def test_amount_tolerance_edge_and_extra_citations_are_fine():
    assert score_case({**GOOD, "amount": 99.5}, EXPECTED) == 1.0          # exactly 1.0 away
    assert score_case({**GOOD, "amount": 99.49}, EXPECTED) < 1.0
    assert score_case({**GOOD, "citations": GOOD["citations"] + ["PO-1", "AP-POL-3.2"]}, EXPECTED) == 1.0


def test_several_accepted_reason_codes():
    assert score_case({**GOOD, "reason_code": "PRICE_VARIANCE"}, {**EXPECTED, "reason_code": ["QTY_SHORT", "PRICE_VARIANCE"]}) == 1.0


def test_key_numbers_must_appear_anywhere_in_the_result():
    expected = {**EXPECTED, "key_numbers": [40, 46.0]}
    result = {**GOOD, "lines": [{"expected": 40.0, "invoiced": 46.0, "ok": False}]}
    assert score_case(result, expected) == 1.0
    assert score_case(GOOD, expected) < 1.0
    assert numbers_in({"a": [1, {"b": 2.5}], "c": True, "d": "7"}) == [1.0, 2.5]


def test_a_result_that_breaks_the_schema_scores_zero():
    bad = {k: v for k, v in GOOD.items() if k != "trace_id"}
    score, problems = score_details(bad, EXPECTED)
    assert score == 0.0 and "trace_id" in problems[0]
    assert score_case({**GOOD, "decision": "maybe"}, EXPECTED) == 0.0


# ---- pacing ----

def test_pacer_spaces_calls_at_least_sixty_over_rpm_apart():
    now, slept = [0.0], []
    pacer = Pacer(rpm=10, clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    pacer.wait()                       # first call: no wait
    now[0] += 2.0                      # 2s of other work
    pacer.wait()                       # must wait the remaining 4s
    pacer.wait()                       # and 6s again
    assert slept == [pytest.approx(4.0), pytest.approx(6.0)]


def test_pacer_is_off_by_default_and_does_not_wait_when_calls_are_already_far_apart():
    p = Pacer(rpm=0, sleep=lambda s: pytest.fail("should not sleep"))
    p.wait(), p.wait()
    now = [0.0]
    q = Pacer(rpm=10, clock=lambda: now[0], sleep=lambda s: pytest.fail("should not sleep"))
    q.wait()
    now[0] = 100.0
    q.wait()


def test_every_attempt_waits_its_turn(monkeypatch):
    turns = []
    monkeypatch.setattr(pacing, "PACER", type("P", (), {"wait": lambda self: turns.append(1)})())

    class Flaky:
        n = 0

        def invoke(self, messages, config=None):
            Flaky.n += 1
            if Flaky.n < 3:
                raise ModelRateLimitError("429 per minute")
            return "ok"
    assert invoke_with_backoff(Flaky(), ["x"], sleep=lambda s: None) == "ok" and len(turns) == 3


# ---- daily quota ----

def test_daily_quota_is_recognised_from_the_error_text():
    assert is_daily_quota(ModelRateLimitError("quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    assert is_daily_quota(ModelRateLimitError("Quota exceeded: requests per day"))
    assert not is_daily_quota(ModelRateLimitError("quotaId: GenerateRequestsPerMinutePerProjectPerModel-FreeTier"))


def test_daily_quota_is_not_retried():
    seen = []

    class Out:
        def invoke(self, messages, config=None):
            seen.append(1)
            raise ModelRateLimitError("GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    with pytest.raises(DailyQuotaExhausted):
        invoke_with_backoff(Out(), ["x"], sleep=lambda s: pytest.fail("must not wait"))
    assert len(seen) == 1


# ---- the eval command ----

def make_cases(tmp_path, n=3):
    cases, expected = tmp_path / "cases", tmp_path / "expected"
    cases.mkdir(), expected.mkdir()
    for i in range(1, n + 1):
        (cases / f"C{i}.json").write_text(json.dumps({"case_id": f"C{i}", "input": {"invoice_id": f"INV-{i}"}}), encoding="utf-8")
        (expected / f"C{i}.json").write_text(json.dumps({**EXPECTED, "case_id": f"C{i}"}), encoding="utf-8")
    return cases


def test_eval_prints_pass_fail_total_and_calls_and_writes_the_score(tmp_path):
    logger = JsonlCallLogger(tmp_path / "log.jsonl")

    def fake_run(case, auto_approve):
        if case["case_id"] == "C2":
            logger.calls += 2
            return {**GOOD, "case_id": "C2", "decision": "pay", "reason_code": "CLEAN_MATCH", "needs_human": False}
        if case["case_id"] == "C3":
            raise RuntimeError("boom")
        return {**GOOD, "case_id": case["case_id"]}
    lines = []
    code = run_eval(make_cases(tmp_path), fake_run, tmp_path / "out", tmp_path / "tests" / "score.json", logger, lines.append)
    text = "\n".join(lines)
    assert code == 0
    assert "C1  PASS" in text and "C2  FAIL  (model calls: 2)" in text and "C3  FAIL" in text and "RuntimeError: boom" in text
    assert "Passed 1 of 3 cases" in text and "Model calls used: 2" in text
    score = json.loads((tmp_path / "tests" / "score.json").read_text(encoding="utf-8"))
    assert score["cases"] == 3 and [c["case_id"] for c in score["per_case"]] == ["C1", "C2", "C3"]
    assert score["per_case"][0]["score"] == 1.0 and score["score"] == pytest.approx(round(100 * (1 + 0.4 + 0) / 3, 1), abs=0.1)
    assert (tmp_path / "out" / "C1.json").exists()


def test_eval_stops_with_a_clear_message_when_the_daily_quota_runs_out(tmp_path):
    logger = JsonlCallLogger(tmp_path / "log.jsonl")

    def fake_run(case, auto_approve):
        if case["case_id"] == "C2":
            raise DailyQuotaExhausted("daily")
        return {**GOOD, "case_id": case["case_id"]}
    lines = []
    code = run_eval(make_cases(tmp_path), fake_run, tmp_path / "out", tmp_path / "tests" / "score.json", logger, lines.append)
    text = "\n".join(lines)
    assert code == 2 and "STOPPED" in text and "daily request quota" in text and "1 of 3 cases finished" in text
    assert "C3" not in text                                           # nothing was tried after the stop
    assert not (tmp_path / "tests" / "score.json").exists()           # an incomplete run is not scored


# ---- other_reasons (our own extra field, checked only when the expected file has it) ----

def test_other_reasons_are_checked_only_when_expected_has_them():
    assert score_case(GOOD, EXPECTED) == 1.0                                       # not in expected: ignored
    assert score_case({**GOOD, "other_reasons": ["PRICE_VARIANCE"]}, EXPECTED) == 1.0
    expected = {**EXPECTED, "other_reasons": ["PRICE_VARIANCE"]}
    assert score_case({**GOOD, "other_reasons": ["PRICE_VARIANCE"]}, expected) == 1.0
    assert score_case({**GOOD, "other_reasons": ["GST_MISMATCH", "PRICE_VARIANCE"]}, expected) == 1.0   # extras are fine
    score, failures = score_details({**GOOD, "other_reasons": ["GST_MISMATCH"]}, expected)
    assert score == pytest.approx(5 / 6) and failures[0].startswith("other_reasons: missing ['PRICE_VARIANCE']")
    assert score_case(GOOD, expected) < 1.0                                         # result has no other_reasons at all


def test_eval_runs_several_folders_as_one_run(tmp_path):
    (tmp_path / "a").mkdir()
    first = make_cases(tmp_path / "a", 2)
    second = tmp_path / "b" / "cases"
    second.mkdir(parents=True)
    (tmp_path / "b" / "expected").mkdir()
    (second / "D1.json").write_text(json.dumps({"case_id": "D1", "input": {"invoice_id": "INV-9"}}), encoding="utf-8")
    (tmp_path / "b" / "expected" / "D1.json").write_text(json.dumps({**EXPECTED, "case_id": "D1"}), encoding="utf-8")
    logger = JsonlCallLogger(tmp_path / "log.jsonl")
    lines = []
    code = run_eval([first, second], lambda case, auto_approve: {**GOOD, "case_id": case["case_id"]},
                    tmp_path / "out", tmp_path / "score.json", logger, lines.append)
    score = json.loads((tmp_path / "score.json").read_text(encoding="utf-8"))
    assert code == 0 and score["cases"] == 3 and [c["case_id"] for c in score["per_case"]] == ["C1", "C2", "D1"]
    assert "Passed 3 of 3 cases" in "\n".join(lines)

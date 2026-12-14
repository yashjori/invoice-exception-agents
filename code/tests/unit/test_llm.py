import json

import pytest
from langchain_core.exceptions import ModelRateLimitError
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from app.llm.call_log import JsonlCallLogger
from app.llm.factory import make_model, model_id_for
from app.llm.retry import invoke_with_backoff


class Flaky:
    """Raises a 429 a few times, then answers."""

    def __init__(self, fails, error=ModelRateLimitError):
        self.fails, self.error, self.seen = fails, error, []

    def invoke(self, messages, config=None):
        self.seen.append(config["metadata"]["attempt"])
        if len(self.seen) <= self.fails:
            raise self.error("429")
        return "ok"


def test_retry_waits_longer_each_time_then_succeeds():
    waits, flaky = [], Flaky(fails=2)
    assert invoke_with_backoff(flaky, ["hi"], sleep=waits.append) == "ok"
    assert flaky.seen == [1, 2, 3]
    assert 2 <= waits[0] < 2.6 and 4 <= waits[1] < 4.6


def test_retry_gives_up_after_max_attempts():
    flaky = Flaky(fails=10)
    with pytest.raises(ModelRateLimitError):
        invoke_with_backoff(flaky, ["hi"], max_attempts=3, sleep=lambda s: None)
    assert flaky.seen == [1, 2, 3]


def test_other_errors_are_not_retried():
    flaky = Flaky(fails=10, error=ValueError)
    with pytest.raises(ValueError):
        invoke_with_backoff(flaky, ["hi"], sleep=lambda s: None)
    assert flaky.seen == [1]


def test_every_call_is_logged_to_jsonl(tmp_path):
    path = tmp_path / "logs" / "calls.jsonl"
    model = FakeListChatModel(responses=["hello back"])
    meta = {"node": "quantity_check", "case_id": "C1", "trace_id": "T1", "attempt": 1}
    model.invoke("hello", config={"callbacks": [JsonlCallLogger(path)], "metadata": meta})
    (line,) = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert line["status"] == "ok" and line["response"] == "hello back"
    assert (line["node"], line["case_id"], line["trace_id"], line["attempt"]) == ("quantity_check", "C1", "T1", 1)
    assert line["prompt"][0][0]["content"] == "hello" and line["seconds"] >= 0


def test_failed_calls_are_logged_too(tmp_path):
    path = tmp_path / "calls.jsonl"
    logger = JsonlCallLogger(path)
    logger.on_chat_model_start({}, [[]], run_id="r1", metadata={"node": "n"})
    logger.on_llm_error(ModelRateLimitError("429 slow down"), run_id="r1")
    line = json.loads(path.read_text(encoding="utf-8"))
    assert line["status"] == "error" and "429" in line["error"]


def test_model_id_comes_from_env(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL_QUANTITY", raising=False)
    assert model_id_for("quantity") == "gemini-3.5-flash-lite"
    monkeypatch.setenv("GEMINI_MODEL", "gemini-x")
    assert model_id_for("quantity") == "gemini-x"
    monkeypatch.setenv("GEMINI_MODEL_QUANTITY", "gemini-y")
    assert model_id_for("quantity") == "gemini-y"


def test_gemini_25_is_refused(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    with pytest.raises(ValueError):
        model_id_for("quantity")


def test_factory_builds_model_without_calling_the_api(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL_QUANTITY", raising=False)
    model = make_model("quantity")
    assert model.model == "gemini-3.5-flash-lite" and model.max_retries == 1


def test_factory_needs_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        make_model("quantity")


def test_events_go_to_the_same_log(tmp_path):
    path = tmp_path / "calls.jsonl"
    JsonlCallLogger(path).event(type="plan", case_id="C1", steps=[1])
    line = json.loads(path.read_text(encoding="utf-8"))
    assert line["type"] == "plan" and line["case_id"] == "C1" and line["time"]

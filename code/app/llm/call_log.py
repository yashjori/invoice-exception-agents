"""A LangChain callback that writes one JSON line for every model call (plus plan and validation events)."""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler


class JsonlCallLogger(BaseCallbackHandler):
    """Logs each call: when it started, which node and case, the prompt, the answer, tokens, time.

    Pass it in the config: model.invoke(messages, config={"callbacks": [logger], "metadata": {...}}).
    The metadata keys we use are node, case_id, trace_id and attempt (set by our code).
    Keys are never in the prompt or the log, because we only log the messages we send.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._open_calls: dict = {}  # run_id -> info collected at the start of the call
        self.calls = 0               # every request we sent, including retries (each one counts against the quota)

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
        meta = metadata or {}
        self.calls += 1
        self._open_calls[run_id] = {
            "t0": time.monotonic(),
            "time": datetime.now(timezone.utc).isoformat(),
            "node": meta.get("node"),
            "case_id": meta.get("case_id"),
            "trace_id": meta.get("trace_id"),
            "attempt": meta.get("attempt"),
            "model": meta.get("ls_model_name"),
            "prompt": [[{"role": m.type, "content": m.content} for m in batch] for batch in messages],
        }

    def on_llm_end(self, response, *, run_id, **kwargs):
        info = self._open_calls.pop(run_id, None)
        if info is None:
            return
        message = response.generations[0][0].message
        self._write(info, status="ok", response=response.generations[0][0].text,
                    usage=getattr(message, "usage_metadata", None))

    def on_llm_error(self, error, *, run_id, **kwargs):
        info = self._open_calls.pop(run_id, None)
        if info is None:
            return
        self._write(info, status="error", error=f"{type(error).__name__}: {error}")

    def event(self, **fields) -> None:
        """Log something that is not a model call (a plan, a failed validation, ...)."""
        self._append({"time": datetime.now(timezone.utc).isoformat(), **fields})

    def _write(self, info: dict, **extra) -> None:
        line = {"type": "model_call", **{k: v for k, v in info.items() if k != "t0"}}
        line["seconds"] = round(time.monotonic() - info["t0"], 3)
        line.update(extra)
        self._append(line)

    def _append(self, line: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


_shared = None


def shared_logger() -> JsonlCallLogger:
    """One logger for the whole process, so `eval` can count the calls of every case."""
    global _shared
    if _shared is None:
        from app.config import log_path
        _shared = JsonlCallLogger(log_path())
    return _shared

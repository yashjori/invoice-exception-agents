"""Retry with backoff when Gemini answers 429 (rate limit). Stop at once if the DAILY quota is used up."""
import random
import time
from typing import Any, Callable

from langchain_core.exceptions import ModelRateLimitError

from app.llm import pacing


class DailyQuotaExhausted(Exception):
    """The free-tier requests-per-day quota is used up. Waiting a few seconds will not help."""


def is_daily_quota(error: BaseException) -> bool:
    """Gemini names the quota that was hit (for example '...RequestsPerDay...') in its 429 message.

    Assumption: we have not seen a real daily-quota error yet, so this matches on 'PerDay' / 'per day'
    in the message. If the real wording differs, change it here.
    """
    text = str(error).lower().replace("_", "").replace(" ", "")
    return "perday" in text or "requestsperday" in text


def invoke_with_backoff(
    runnable: Any,
    messages: list,
    config: dict | None = None,
    max_attempts: int = 4,
    base_delay: float = 2.0,
    sleep: Callable[[float], None] | None = None,
) -> Any:
    """Call runnable.invoke(messages). On a per-minute 429, wait 2s, 4s, 8s... (plus jitter) and retry.

    Every attempt first waits its turn in the pacer. A daily-quota 429 raises DailyQuotaExhausted
    straight away. Any other error is raised at once. Each attempt gets its number in the call metadata.
    """
    config = dict(config or {})
    for attempt in range(1, max_attempts + 1):
        config["metadata"] = {**config.get("metadata", {}), "attempt": attempt}
        pacing.PACER.wait()
        try:
            return runnable.invoke(messages, config=config)
        except ModelRateLimitError as e:
            if is_daily_quota(e):
                raise DailyQuotaExhausted(str(e)) from e
            if attempt == max_attempts:
                raise
            (sleep or time.sleep)(base_delay * 2 ** (attempt - 1) + random.uniform(0, 0.5))   # looked up now, so tests can replace it

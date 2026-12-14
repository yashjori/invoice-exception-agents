"""Keep model calls under the per-minute limit by spacing them out."""
import os
import sys
import time

DEFAULT_RPM = 10  # a cautious guess; set GEMINI_RPM to your real limit


class Pacer:
    """wait() sleeps just long enough that calls are at least 60/rpm seconds apart.

    Equal spacing means we can never send more than `rpm` calls in any minute.
    rpm=0 turns pacing off (this is the default, so unit tests never sleep).
    """

    def __init__(self, rpm: float = 0, clock=time.monotonic, sleep=time.sleep, notify=None):
        self.interval = 60.0 / rpm if rpm else 0.0
        self.clock, self.sleep, self.notify = clock, sleep, notify
        self.last_call = None

    def wait(self) -> None:
        if self.interval and self.last_call is not None:
            gap = self.last_call + self.interval - self.clock()
            if gap > 0:
                if self.notify and gap >= 1:
                    self.notify(f"Pacing: waiting {gap:.0f}s to stay under the per-minute limit")
                self.sleep(gap)
        self.last_call = self.clock()


PACER = Pacer()  # off until the command line turns it on


def configure_from_env() -> Pacer:
    """Called by `run` and `eval`: pace real calls using GEMINI_RPM (or the default)."""
    global PACER
    rpm = float(os.environ.get("GEMINI_RPM") or DEFAULT_RPM)
    PACER = Pacer(rpm, notify=lambda m: print(m, file=sys.stderr))
    return PACER

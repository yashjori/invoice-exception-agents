"""The `run` command: run one case, write its result file, and turn failures into a clear message and exit code."""
import json
from pathlib import Path

from app.errors import CaseError
from app.llm.retry import DailyQuotaExhausted


def execute_run(case_file, out_file, run_case, echo=print, auto_approve: bool = False) -> int:
    """Returns the exit code: 0 done, 1 the run failed (nothing written), 2 the Gemini daily quota is used up."""
    case = json.loads(Path(case_file).read_text(encoding="utf-8"))
    try:
        result = run_case(case, auto_approve=auto_approve)
    except DailyQuotaExhausted:
        echo(f"error: the Gemini daily request quota is used up, so {case['case_id']} was not finished and nothing was recorded. "
             "The daily quota resets at midnight Pacific time; run it again after that.")
        return 2
    except CaseError as e:
        echo(f"error: {e}")
        return 1
    out = Path(out_file)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0

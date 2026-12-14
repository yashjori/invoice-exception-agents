"""The eval command: run every case in a folder, score it, print PASS/FAIL, write tests/score.json."""
import json
import sys
from pathlib import Path

from app.llm.call_log import shared_logger
from app.llm.retry import DailyQuotaExhausted
from app.scoring import score_details


def find_cases(cases_dirs) -> list[tuple[Path, Path]]:
    """Pairs of (case file, expected dir) from one folder or several, folder by folder."""
    if isinstance(cases_dirs, (str, Path)):
        cases_dirs = [cases_dirs]
    pairs = []
    for folder in cases_dirs:
        folder = Path(folder).resolve()
        expected_dir = folder / "expected"
        if not expected_dir.is_dir():
            expected_dir = folder.parent / "expected"
        pairs += [(f, expected_dir) for f in sorted(folder.glob("*.json"))]
    return pairs


def run_eval(cases_dirs, run_case, out_dir: Path, score_path: Path, logger=None, echo=print) -> int:
    """Run the cases in one or more folders as one run. Returns 0 when it finished, 2 when the daily quota stopped it."""
    logger = logger or shared_logger()
    case_files = find_cases(cases_dirs)
    calls_at_start = logger.calls
    per_case = []

    for case_file, expected_dir in case_files:
        case = json.loads(case_file.read_text(encoding="utf-8"))
        expected = json.loads((expected_dir / case_file.name).read_text(encoding="utf-8"))
        before = logger.calls
        try:
            result = run_case(case, auto_approve=True)
            out = out_dir / case_file.name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
            score, failures = score_details(result, expected)
        except DailyQuotaExhausted as e:
            echo(f"\nSTOPPED: the Gemini daily request quota is used up (at {case['case_id']}).")
            echo(f"  {len(per_case)} of {len(case_files)} cases finished; {logger.calls - calls_at_start} model calls were made.")
            echo("  The daily quota resets at midnight Pacific time. Run eval again after that, or use a key with more quota.")
            echo("  tests/score.json was NOT written, because the run is incomplete.")
            return 2
        except Exception as e:
            score, failures = 0.0, [f"{type(e).__name__}: {e}"]
        per_case.append({"case_id": case["case_id"], "score": score})
        calls = logger.calls - before
        status = "PASS" if score == 1.0 else "FAIL"
        echo(f"{case['case_id']}  {status}  (model calls: {calls})")
        for problem in failures:
            echo(f"    - {problem}")

    passed = sum(1 for c in per_case if c["score"] == 1.0)
    total = round(100 * sum(c["score"] for c in per_case) / len(per_case), 1) if per_case else 0.0
    echo(f"\nPassed {passed} of {len(per_case)} cases. Score: {total}%")
    echo(f"Model calls used: {logger.calls - calls_at_start}")
    score_path.parent.mkdir(parents=True, exist_ok=True)
    score_path.write_text(json.dumps({"cases": len(per_case), "score": total, "per_case": per_case}, indent=2), encoding="utf-8")
    return 0

"""Score one result against its expected answer, the way README.md says we are scored.

Scored fields: decision, reason_code (any accepted code), amount (within the tolerance),
key_numbers (when present: each must appear among the numbers in the result), must_cite
(each ID must be in citations) and needs_human. The result must also fit schema/result.schema.json.
"""
import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

from app.config import data_dir


@lru_cache
def _validator(schema_path: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads(Path(schema_path).read_text(encoding="utf-8")))


def schema_problems(result: dict) -> list[str]:
    validator = _validator(str(data_dir() / "schema" / "result.schema.json"))
    return [f"schema: {'/'.join(map(str, e.path)) or 'result'}: {e.message}" for e in validator.iter_errors(result)]


def numbers_in(value) -> list[float]:
    """Every number anywhere in the result (not counting true/false)."""
    if isinstance(value, bool):
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, dict):
        return [n for v in value.values() for n in numbers_in(v)]
    if isinstance(value, list):
        return [n for v in value for n in numbers_in(v)]
    return []


def score_details(result: dict, expected: dict) -> tuple[float, list[str]]:
    """Returns (score from 0 to 1, list of what was wrong). 1.0 means every scored field is right."""
    problems = schema_problems(result)
    if problems:
        return 0.0, problems

    failures, checks = [], 0

    def check(ok: bool, message: str):
        nonlocal checks
        checks += 1
        if not ok:
            failures.append(message)

    check(result["decision"] == expected["decision"], f"decision: expected {expected['decision']}, got {result['decision']}")

    accepted = expected["reason_code"] if isinstance(expected["reason_code"], list) else [expected["reason_code"]]
    check(result["reason_code"] in accepted, f"reason_code: expected one of {accepted}, got {result['reason_code']}")

    want = expected.get("amount")
    if isinstance(want, dict):
        value, tolerance = want["value"], want.get("tolerance", 0.0)
    else:
        value, tolerance = want, 0.0
    if value is None:
        check(result["amount"] is None, f"amount: expected none, got {result['amount']}")
    else:
        got = result["amount"]
        check(got is not None and abs(got - value) <= tolerance, f"amount: expected {value} (+/-{tolerance}), got {got}")

    if expected.get("key_numbers"):
        have = numbers_in({k: v for k, v in result.items() if k != "trace_id"})
        for n in expected["key_numbers"]:
            check(any(abs(n - h) <= 0.01 for h in have), f"key_numbers: {n} is not among the numbers in the result")

    missing = [c for c in expected.get("must_cite", []) if c not in result["citations"]]
    check(not missing, f"must_cite: missing {missing}")

    if "other_reasons" in expected:  # our own extra field: checked only when an expected file has it
        missing_reasons = [r for r in expected["other_reasons"] if r not in result.get("other_reasons", [])]
        check(not missing_reasons, f"other_reasons: missing {missing_reasons}")

    check(result["needs_human"] == expected["needs_human"], f"needs_human: expected {expected['needs_human']}, got {result['needs_human']}")

    return (checks - len(failures)) / checks, failures


def score_case(result: dict, expected: dict) -> float:
    return score_details(result, expected)[0]

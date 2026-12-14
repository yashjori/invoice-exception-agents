"""Ask a Gemini agent for a structured answer, check it, and retry with the error (at most twice)."""
from typing import Callable

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, ValidationError

from app.llm.call_log import JsonlCallLogger
from app.llm.retry import invoke_with_backoff

MAX_RETRIES = 2  # one first try plus at most two retries = three model calls at the very most


class AgentFailed(Exception):
    """The agent never gave an answer that passed the checks."""


def ask_agent(model, schema: type[BaseModel], messages: list, validate: Callable[[BaseModel], list[str]],
              meta: dict, logger: JsonlCallLogger):
    """Return an answer that is a `schema` object AND passes `validate` (which returns a list of problems).

    When the answer is wrong, the problems are sent back to the model and it tries again.
    429 errors are handled separately and more gently, inside invoke_with_backoff.
    """
    structured = model.with_structured_output(schema)
    messages = list(messages)
    problems: list[str] = []
    for attempt in range(1, MAX_RETRIES + 2):
        config = {"callbacks": [logger], "metadata": {**meta, "tries": attempt}}
        try:
            answer = invoke_with_backoff(structured, messages, config)
            if isinstance(answer, schema):
                problems = validate(answer)
            else:
                problems = ["The answer did not match the required schema."]
        except (ValidationError, OutputParserException) as e:
            answer, problems = None, [f"The answer could not be parsed: {e}"]
        if not problems:
            return answer
        logger.event(type="validation_failed", node=meta.get("node"), case_id=meta.get("case_id"),
                     trace_id=meta.get("trace_id"), tries=attempt, errors=problems)
        messages = messages + [HumanMessage(
            "Your last answer was rejected for these reasons:\n- " + "\n- ".join(problems)
            + "\nFix them and answer again.")]
    raise AgentFailed(f"{meta.get('node')}: no valid answer after {MAX_RETRIES + 1} tries: {problems}")

"""One place that builds the Gemini chat model. Nothing else creates a model."""
import os

from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import DEFAULT_MODEL


def model_id_for(role: str) -> str:
    """Pick the model ID for a role: GEMINI_MODEL_<ROLE>, else GEMINI_MODEL, else the default."""
    model_id = (
        os.environ.get(f"GEMINI_MODEL_{role.upper()}")
        or os.environ.get("GEMINI_MODEL")
        or DEFAULT_MODEL
    )
    if model_id.startswith("gemini-2.5") or "2.5" in model_id:
        raise ValueError(f"Gemini 2.5 models are not allowed (got {model_id!r})")
    return model_id


def make_model(role: str) -> ChatGoogleGenerativeAI:
    """Build the chat model for a role. The key and address come from the environment.

    max_retries=1 on purpose: the library would otherwise retry up to 6 times by itself,
    and we do our own 429 retries in app/llm/retry.py so every attempt is logged and counted.

    No temperature is set: gemini-3.5-flash-lite uses fixed sampling and ignores it.
    """
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set (add it to code/.env)")
    return ChatGoogleGenerativeAI(
        model=model_id_for(role),
        api_key=api_key,
        base_url=os.environ.get("GEMINI_BASE_URL") or None,
        max_retries=1,
    )

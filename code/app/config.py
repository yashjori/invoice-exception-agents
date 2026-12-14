"""Settings read from the environment (code/.env is loaded by app/__main__.py)."""
import os
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = CODE_DIR.parent

DEFAULT_MODEL = "gemini-3.5-flash-lite"


def data_dir() -> Path:
    """Folder that holds data/ and docs/. Read each time so tests can change it."""
    return Path(os.environ.get("DATA_DIR") or REPO_DIR)


def log_path() -> Path:
    return Path(os.environ.get("LLM_LOG_PATH") or CODE_DIR / "logs" / "llm_calls.jsonl")


def mock_dir() -> Path:
    """Where the mock ERP files go (mock_system/ at the repo root)."""
    return Path(os.environ.get("MOCK_SYSTEM_DIR") or REPO_DIR / "mock_system")

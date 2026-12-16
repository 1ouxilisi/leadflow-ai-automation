from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT / "data" / "leadflow.db"
EVAL_EMAILS = ROOT / "eval" / "sample_emails.jsonl"
RESULTS_DIR = ROOT / "results"
NOTIFY_LOG = ROOT / "data" / "notifications.jsonl"

CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "0.7"))
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "30"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))


def db_path() -> Path:
    return Path(os.getenv("LEADFLOW_DB", str(DEFAULT_DB_PATH)))
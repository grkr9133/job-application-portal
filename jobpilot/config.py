"""Paths and settings. Everything personal lives under data/ (git-ignored)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:  # optional: lets you keep ANTHROPIC_API_KEY etc. in a .env file
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass

# Claude model used for scoring, tailoring and answering questions.
MODEL = os.environ.get("JOBPILOT_MODEL", "claude-opus-5-5")

# Sent with every request to job boards, so they can see who is asking.
USER_AGENT = "JobPilot/0.1 (personal job search assistant)"


def data_dir() -> Path:
    d = Path(os.environ.get("JOBPILOT_DATA_DIR") or ROOT / "data")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sub(name: str) -> Path:
    d = data_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "jobpilot.db"


def profile_path() -> Path:
    return data_dir() / "profile.json"


def files_dir() -> Path:
    return _sub("files")


def job_dir(job_id: int) -> Path:
    d = files_dir() / f"job-{job_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def logs_dir() -> Path:
    return _sub("logs")


def browser_profile_dir() -> Path:
    """Persistent Chromium profile, so sign-ins (e.g. Workday accounts) survive between runs."""
    return _sub("browser-profile")

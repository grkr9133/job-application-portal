"""Your profile and settings, stored as data/profile.json."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from . import config

DEFAULTS: dict = {
    # Contact
    "first_name": "",
    "last_name": "",
    "preferred_name": "",
    "email": "",
    "phone": "",
    "location": "",  # City, State/Region, Country
    "address": "",
    "postal_code": "",
    "linkedin": "",
    "github": "",
    "portfolio": "",
    "pronouns": "",
    # Work
    "current_company": "",
    "current_title": "",
    "years_experience": "",
    "work_authorization": "",  # e.g. "US citizen" or "F-1 OPT, STEM extension through 2028"
    "authorized_in_country": "",  # "Yes" / "No": legally authorized to work in the country you live in
    "needs_sponsorship": "",  # "Yes" / "No"
    "willing_to_relocate": "",  # "Yes" / "No" / free text
    "work_arrangement": "",  # e.g. "Remote or hybrid"
    "salary_expectation": "",
    "notice_period": "",
    "earliest_start_date": "",
    "how_heard": "",  # default answer to "How did you hear about us?"
    # Voluntary self-identification (US EEO). Leave as-is to decline.
    "gender": "Decline to self-identify",
    "hispanic_latino": "Decline to self-identify",
    "race_ethnicity": "Decline to self-identify",
    "veteran_status": "Decline to self-identify",
    "disability_status": "Decline to self-identify",
    # Resume
    "resume_markdown": "",  # master resume: the source of truth for every tailored version
    "resume_pdf": "",  # uploaded original, relative to data/files/
    "about_me": "",  # extra facts the AI may use when answering questions
    # What you're looking for
    "search": {
        "titles": [],  # a job matches if its title contains any of these
        "exclude": [],  # ...and none of these
        "locations": [],  # ...and its location contains any of these (empty = anywhere)
        "remote_ok": True,  # remote jobs match regardless of location
    },
    # Autopilot: what runs in the background while the app is open
    "autopilot": {
        "enabled": False,
        "sync_every_hours": 6,
        "min_score": 70,  # prepare (and auto-apply to) jobs scoring at least this
        "max_score_per_run": 30,
        "max_prepare_per_run": 10,
        "apply_mode": "review",  # review: you check and click Submit | auto: JobPilot submits
        "daily_limit": 10,  # max automatic submissions per day
        "headless": True,  # auto mode: run the browser invisibly
        "allow_consent": False,  # auto mode: tick standard privacy/accuracy acknowledgements
    },
    "paper_size": "Letter",  # Letter or A4
    # Who does the AI work: "off" (free, no AI), "local" (free, Ollama on this computer) or "claude" (paid API)
    "ai": {
        "provider": "off",
        "local_model": "qwen2.5:3b",
        "ollama_url": "http://127.0.0.1:11434",
        "cover_letter_template": "",  # used when AI is off; {title}, {company}, {first_name}... are filled in
    },
}

ESSENTIALS = {
    "first_name": "First name",
    "last_name": "Last name",
    "email": "Email",
    "phone": "Phone",
    "location": "Location",
}


def load() -> dict:
    path = config.profile_path()
    data = json.loads(path.read_text()) if path.exists() else {}
    return _merge(copy.deepcopy(DEFAULTS), data)


def save(profile: dict) -> None:
    path = config.profile_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(profile, indent=2, ensure_ascii=False))
    tmp.replace(path)


def full_name(profile: dict) -> str:
    return f"{profile.get('first_name', '').strip()} {profile.get('last_name', '').strip()}".strip()


def missing_essentials(profile: dict) -> list[str]:
    return [label for key, label in ESSENTIALS.items() if not str(profile.get(key, "")).strip()]


def master_resume_pdf(profile: dict) -> Path | None:
    name = profile.get("resume_pdf") or ""
    if not name:
        return None
    path = config.files_dir() / name
    return path if path.exists() else None


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = _merge(base[key], value)
        else:
            base[key] = value
    return base

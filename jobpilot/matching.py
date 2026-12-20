"""Cheap keyword filter that decides which jobs are worth scoring with AI."""
from __future__ import annotations

import re
from typing import Mapping


def _terms(values) -> list[str]:
    return [v.strip().lower() for v in values or [] if v and v.strip()]


def _has(text: str, term: str) -> bool:
    # word-boundary match so "ml" doesn't match "html"
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) is not None


def matches(job: Mapping, search: Mapping) -> bool:
    title = (job["title"] or "").lower()
    location = (job["location"] or "").lower()

    titles = _terms(search.get("titles"))
    if titles and not any(_has(title, t) for t in titles):
        return False
    if any(_has(title, t) for t in _terms(search.get("exclude"))):
        return False

    places = _terms(search.get("locations"))
    if places and location:  # jobs with no location listed are kept
        remote = search.get("remote_ok", True) and "remote" in location
        if not remote and not any(p in location for p in places):
            return False
    return True

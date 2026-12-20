from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass
class Posting:
    """One job as found on a job board, before it's stored."""

    source: str  # greenhouse | lever | ashby | workday | web | manual
    external_id: str  # unique within the source
    company_name: str
    title: str
    location: str
    url: str  # the public job posting
    apply_url: str  # where the application form lives
    description: str  # plain text
    posted_at: str | None = None  # ISO 8601


class SourceError(Exception):
    """A job board couldn't be read (doesn't exist, closed, unreachable...)."""


def iso_from_ms(value) -> str | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).replace(microsecond=0).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def display_name(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title()

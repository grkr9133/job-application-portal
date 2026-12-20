"""Ashby public job posting API: https://developers.ashbyhq.com/docs/public-job-posting-api"""
from __future__ import annotations

import httpx

from ..textutil import html_to_text
from .base import Posting, SourceError, display_name

NAME = "ashby"
LABEL = "Ashby"
API = "https://api.ashbyhq.com/posting-api/job-board"


def fetch_board(board: str, client: httpx.Client, **_) -> list[Posting]:
    r = client.get(f"{API}/{board}", params={"includeCompensation": "true"})
    if r.status_code == 404:
        raise SourceError(f"Ashby has no job board called '{board}'.")
    r.raise_for_status()
    return [to_posting(board, j) for j in r.json().get("jobs", []) if j.get("isListed", True)]


def fetch_job(board: str, job_id: str, client: httpx.Client) -> Posting:
    wanted = f"{board}/{job_id}"
    for posting in fetch_board(board, client):
        if posting.external_id == wanted:
            return posting
    raise SourceError("That Ashby job is closed or doesn't exist.")


def to_posting(board: str, j: dict) -> Posting:
    location = (j.get("location") or "").strip()
    extra = [
        s.get("location") for s in j.get("secondaryLocations") or [] if isinstance(s, dict) and s.get("location")
    ]
    if extra:
        location = "; ".join([location, *extra]) if location else "; ".join(extra)
    workplace = (j.get("workplaceType") or "").lower()
    if (workplace == "remote" or (not workplace and j.get("isRemote"))) and "remote" not in location.lower():
        location = f"{location} (Remote)" if location else "Remote"

    description = j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml"))
    pay = (j.get("compensation") or {}).get("compensationTierSummary")
    if pay:
        description = f"{description}\n\nCompensation: {pay}"

    url = j.get("jobUrl") or f"https://jobs.ashbyhq.com/{board}/{j['id']}"
    return Posting(
        source=NAME,
        external_id=f"{board}/{j['id']}",
        company_name=display_name(board),
        title=(j.get("title") or "").strip(),
        location=location,
        url=url,
        apply_url=j.get("applyUrl") or url.rstrip("/") + "/application",
        description=description.strip(),
        posted_at=j.get("publishedAt"),
    )

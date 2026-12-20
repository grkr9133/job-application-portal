"""Greenhouse public job board API: https://developers.greenhouse.io/job-board.html"""
from __future__ import annotations

import html

import httpx

from ..textutil import html_to_text
from .base import Posting, SourceError

NAME = "greenhouse"
LABEL = "Greenhouse"
API = "https://boards-api.greenhouse.io/v1/boards"


def board_name(board: str, client: httpx.Client) -> str | None:
    """The company's display name, or None if the board doesn't exist."""
    r = client.get(f"{API}/{board}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return (r.json().get("name") or "").strip() or None


def fetch_board(board: str, client: httpx.Client, **_) -> list[Posting]:
    r = client.get(f"{API}/{board}/jobs", params={"content": "true"})
    if r.status_code == 404:
        raise SourceError(f"Greenhouse has no job board called '{board}'.")
    r.raise_for_status()
    return [to_posting(board, j) for j in r.json().get("jobs", [])]


def fetch_job(board: str, job_id: str, client: httpx.Client) -> Posting:
    r = client.get(f"{API}/{board}/jobs/{job_id}")
    if r.status_code == 404:
        raise SourceError("That Greenhouse job is closed or doesn't exist.")
    r.raise_for_status()
    return to_posting(board, r.json())


def to_posting(board: str, j: dict) -> Posting:
    job_id = str(j["id"])
    return Posting(
        source=NAME,
        external_id=f"{board}/{job_id}",
        company_name=(j.get("company_name") or board).strip(),
        title=(j.get("title") or "").strip(),
        location=((j.get("location") or {}).get("name") or "").strip(),
        url=j.get("absolute_url") or f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}",
        # The hosted form works for every board, even when the company embeds it on its own site.
        apply_url=f"https://job-boards.greenhouse.io/embed/job_app?for={board}&token={job_id}",
        description=html_to_text(html.unescape(j.get("content") or "")),
        posted_at=j.get("first_published") or j.get("updated_at"),
    )

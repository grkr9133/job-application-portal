"""Lever public postings API: https://github.com/lever/postings-api"""
from __future__ import annotations

import httpx

from ..textutil import html_to_text
from .base import Posting, SourceError, display_name, iso_from_ms

NAME = "lever"
LABEL = "Lever"
HOSTS = ("https://api.lever.co", "https://api.eu.lever.co")


def fetch_board(board: str, client: httpx.Client, **_) -> list[Posting]:
    for host in HOSTS:
        r = client.get(f"{host}/v0/postings/{board}", params={"mode": "json"})
        if r.status_code == 404:
            continue
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list):
            return [to_posting(board, p) for p in data]
    raise SourceError(f"Lever has no job board called '{board}'.")


def fetch_job(board: str, job_id: str, client: httpx.Client) -> Posting:
    for host in HOSTS:
        r = client.get(f"{host}/v0/postings/{board}/{job_id}", params={"mode": "json"})
        if r.status_code == 404:
            continue
        r.raise_for_status()
        return to_posting(board, r.json())
    raise SourceError("That Lever job is closed or doesn't exist.")


def to_posting(board: str, p: dict) -> Posting:
    cats = p.get("categories") or {}
    location = (cats.get("location") or ", ".join(cats.get("allLocations") or [])).strip()
    if (p.get("workplaceType") or "").lower() == "remote" and "remote" not in location.lower():
        location = f"{location} (Remote)" if location else "Remote"

    parts = [p.get("descriptionPlain") or html_to_text(p.get("description"))]
    for section in p.get("lists") or []:
        parts.append(f"{(section.get('text') or '').strip()}\n{html_to_text(section.get('content'))}")
    parts.append(p.get("additionalPlain") or html_to_text(p.get("additional")))
    salary = p.get("salaryRange") or {}
    if salary.get("min") or salary.get("max"):
        parts.append(
            f"Salary range: {salary.get('currency', '')} {salary.get('min', '?')}–{salary.get('max', '?')} "
            f"{salary.get('interval', '')}".strip()
        )

    hosted = p.get("hostedUrl") or f"https://jobs.lever.co/{board}/{p['id']}"
    return Posting(
        source=NAME,
        external_id=f"{board}/{p['id']}",
        company_name=display_name(board),
        title=(p.get("text") or "").strip(),
        location=location,
        url=hosted,
        apply_url=p.get("applyUrl") or hosted.rstrip("/") + "/apply",
        description="\n\n".join(x.strip() for x in parts if x and x.strip()),
        posted_at=iso_from_ms(p.get("createdAt")),
    )

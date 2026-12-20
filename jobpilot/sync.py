"""Pull the latest openings from every company you watch."""
from __future__ import annotations

import sqlite3
import time

import httpx

from . import db, net
from .sources import BOARDS, SourceError


def sync_company(
    conn: sqlite3.Connection, company: sqlite3.Row, client: httpx.Client, keywords: list[str] | None = None
) -> dict:
    source = BOARDS[company["ats"]]
    try:
        postings = source.fetch_board(company["board"], client, keywords=keywords)
    except (SourceError, httpx.HTTPError, ValueError) as exc:
        message = describe_error(exc)
        db.update_company(conn, company["id"], last_error=message[:300], last_synced_at=db.now())
        db.log(conn, "error", f"Couldn't check {company['name']}: {message}")
        return {"company": company["name"], "error": message}

    seen: set[int] = set()
    new = 0
    for posting in postings:
        posting.company_name = company["name"]
        job_id, is_new = db.upsert_job(conn, posting, company["id"])
        seen.add(job_id)
        new += is_new
    # A keyword search only returns part of a Workday board, so absence doesn't mean closed.
    searched = company["ats"] == "workday" and any(k.strip() for k in keywords or [])
    closed = 0 if searched else db.mark_closed(conn, company["id"], seen)
    db.update_company(conn, company["id"], last_synced_at=db.now(), last_error=None, job_count=len(postings))
    conn.commit()

    note = f"{company['name']}: {len(postings)} open roles, {new} new"
    if closed:
        note += f", {closed} closed"
    db.log(conn, "sync", note)
    return {"company": company["name"], "total": len(postings), "new": new, "closed": closed}


def describe_error(exc: Exception) -> str:
    """A short, readable reason a job board couldn't be read."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 429:
            return "The job board is limiting requests right now (HTTP 429). JobPilot tries again on the next check."
        if code >= 500:
            return f"The job board had a server error (HTTP {code}). JobPilot tries again on the next check."
        return f"The job board refused the request (HTTP {code})."
    if isinstance(exc, httpx.TimeoutException):
        return "The job board took too long to answer. JobPilot tries again on the next check."
    if isinstance(exc, httpx.RequestError):
        return "Couldn't connect to the job board. Check your internet connection."
    if isinstance(exc, ValueError):
        return "The job board sent data JobPilot couldn't read."
    return str(exc) or exc.__class__.__name__


def sync_all(
    conn: sqlite3.Connection, client: httpx.Client | None = None, keywords: list[str] | None = None
) -> list[dict]:
    own = client is None
    client = client or net.client()
    try:
        results = []
        for i, company in enumerate(db.list_companies(conn, enabled_only=True)):
            if i:
                time.sleep(0.5)  # be polite to the job boards
            results.append(sync_company(conn, company, client, keywords))
        return results
    finally:
        if own:
            client.close()

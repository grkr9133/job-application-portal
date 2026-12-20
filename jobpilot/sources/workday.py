"""Workday career sites, read through the same public JSON API their own search pages use.

A Workday board is written as "tenant.wdN/Site", e.g. "nvidia.wd5/NVIDIAExternalCareerSite"
for https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

import httpx

from ..textutil import html_to_text
from .base import Posting, SourceError, display_name

NAME = "workday"
LABEL = "Workday"
URL_RE = re.compile(
    r"https?://(?P<tenant>[\w-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?"
    r"(?P<site>[\w-]+)(?P<path>/job/[^?#]+)?",
    re.I,
)
PAGE_SIZE = 20  # Workday's maximum
PAGE_DELAY = 1.0  # seconds between requests: Workday rate-limits clients that page quickly
RETRIES = 3
JSON = {"Accept": "application/json"}


def _send(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """One request, waiting and retrying when Workday says it's busy (HTTP 429/503)."""
    for attempt in range(RETRIES + 1):
        r = client.request(method, url, headers=JSON, **kwargs)
        if r.status_code not in (429, 503) or attempt == RETRIES:
            return r
        try:
            wait = min(30.0, float(r.headers.get("retry-after", "")))
        except ValueError:
            wait = 3.0 * 2**attempt  # 3, 6, 12 seconds
        time.sleep(wait)
    return r


def split_board(board: str) -> tuple[str, str, str]:
    """'nvidia.wd5/NVIDIAExternalCareerSite' -> (host URL, tenant, site)."""
    try:
        host_part, site = board.split("/", 1)
        tenant, wd = host_part.split(".", 1)
    except ValueError as exc:
        raise SourceError(f"'{board}' isn't a Workday board (expected tenant.wdN/Site).") from exc
    return f"https://{tenant}.{wd}.myworkdayjobs.com", tenant, site


def _search(client: httpx.Client, api: str, board: str, text: str, offset: int) -> dict:
    r = _send(client, "POST", f"{api}/jobs",
              json={"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": text})
    if r.status_code in (400, 404, 422):
        raise SourceError(f"Couldn't read the Workday site '{board}' (HTTP {r.status_code}).")
    r.raise_for_status()
    try:
        return r.json()
    except ValueError as exc:
        raise SourceError(f"Workday site '{board}' didn't return job data.") from exc


def count_jobs(board: str, client: httpx.Client) -> int:
    host, tenant, site = split_board(board)
    return int(_search(client, f"{host}/wday/cxs/{tenant}/{site}", board, "", 0).get("total") or 0)


def fetch_board(board: str, client: httpx.Client, *, keywords: list[str] | None = None, limit: int = 300, **_) -> list[Posting]:
    """List jobs (without descriptions; those are fetched per job when needed).

    With keywords, runs one search per keyword, which keeps big employers manageable.
    """
    host, tenant, site = split_board(board)
    api = f"{host}/wday/cxs/{tenant}/{site}"
    searches = [k.strip() for k in (keywords or []) if k and k.strip()][:6] or [""]
    found: dict[str, Posting] = {}
    first = True
    for text in searches:
        offset, total = 0, None
        while offset < limit:
            if not first:
                time.sleep(PAGE_DELAY)
            first = False
            data = _search(client, api, board, text, offset)
            if total is None:  # Workday only reports the total on the first page
                total = int(data.get("total") or 0)
            posts = data.get("jobPostings") or []
            for p in posts:
                path = p.get("externalPath")
                if not path or path in found:
                    continue
                url = f"{host}/{site}{path}"
                found[path] = Posting(
                    source=NAME,
                    external_id=f"{board}{path}",
                    company_name=display_name(tenant),
                    title=(p.get("title") or "").strip(),
                    location=(p.get("locationsText") or "").strip(),
                    url=url,
                    apply_url=url,
                    description="",
                    posted_at=posted_on_to_iso(p.get("postedOn")),
                )
            offset += PAGE_SIZE
            if not posts or offset >= total:
                break
    return list(found.values())


def split_external_id(external_id: str) -> tuple[str, str]:
    """'nvidia.wd5/Site/job/...' -> ('nvidia.wd5/Site', '/job/...')."""
    idx = external_id.find("/job/")
    if idx < 0:
        raise SourceError(f"Not a Workday job id: {external_id}")
    return external_id[:idx], external_id[idx:]


def fetch_details(board: str, path: str, client: httpx.Client) -> dict:
    host, tenant, site = split_board(board)
    r = _send(client, "GET", f"{host}/wday/cxs/{tenant}/{site}{path}")
    if r.status_code == 404:
        raise SourceError("That Workday job is closed or doesn't exist.")
    r.raise_for_status()
    info = r.json().get("jobPostingInfo") or {}
    url = info.get("externalUrl") or f"{host}/{site}{path}"
    return {
        "title": (info.get("title") or "").strip(),
        "location": (info.get("location") or "").strip(),
        "description": html_to_text(info.get("jobDescription")),
        "url": url,
        "posted_at": info.get("startDate") or posted_on_to_iso(info.get("postedOn")),
    }


def fetch_job(board: str, path: str, client: httpx.Client) -> Posting:
    host, tenant, site = split_board(board)
    d = fetch_details(board, path, client)
    return Posting(
        source=NAME,
        external_id=f"{board}{path}",
        company_name=display_name(tenant),
        title=d["title"],
        location=d["location"],
        url=d["url"],
        apply_url=d["url"],
        description=d["description"],
        posted_at=d["posted_at"],
    )


def posted_on_to_iso(text: str | None) -> str | None:
    """'Posted 3 Days Ago' -> ISO date (approximate, as Workday only gives relative dates)."""
    if not text:
        return None
    t = text.lower()
    today = datetime.now(timezone.utc).date()
    if "today" in t:
        day = today
    elif "yesterday" in t:
        day = today - timedelta(days=1)
    else:
        m = re.search(r"(\d+)\+?\s+days?", t)
        if not m:
            return None
        day = today - timedelta(days=int(m.group(1)))
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc).isoformat()

"""Where jobs come from: company job boards you watch, plus any job link you paste."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from ..textutil import slug_candidates
from . import ashby, generic, greenhouse, lever, workday
from .base import Posting, SourceError, display_name

BOARDS = {m.NAME: m for m in (greenhouse, lever, ashby, workday)}
LABELS = {name: m.LABEL for name, m in BOARDS.items()} | {"web": "Web page", "manual": "Added by hand"}

__all__ = ["BOARDS", "LABELS", "Posting", "SourceError", "parse_url", "board_url", "fetch_job_from_url",
           "find_boards", "generic"]


def parse_url(url: str) -> dict | None:
    """Recognise job-board URLs. Returns {'ats', 'board', 'job_id'}; job_id is None for a board URL."""
    url = url.strip()
    u = urlparse(url)
    host = (u.hostname or "").lower()
    path = u.path
    qs = parse_qs(u.query)

    if host.endswith("greenhouse.io"):
        if "/embed/" in path and qs.get("for"):
            return {"ats": "greenhouse", "board": qs["for"][0], "job_id": (qs.get("token") or [None])[0]}
        m = re.match(r"^/([\w-]+)(?:/jobs/(\d+))?", path)
        if m and m.group(1) != "embed":
            return {"ats": "greenhouse", "board": m.group(1), "job_id": m.group(2) or (qs.get("gh_jid") or [None])[0]}
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        m = re.match(r"^/([\w.-]+)(?:/([0-9a-f-]{36}))?", path)
        if m:
            return {"ats": "lever", "board": m.group(1), "job_id": m.group(2)}
    if host == "jobs.ashbyhq.com":
        m = re.match(r"^/([^/]+)(?:/([0-9a-f-]{36}))?", path)
        if m:
            return {"ats": "ashby", "board": unquote(m.group(1)), "job_id": m.group(2)}
    m = workday.URL_RE.match(url)
    if m:
        return {"ats": "workday", "board": f"{m['tenant']}.{m['wd']}/{m['site']}", "job_id": m["path"]}
    return None


def board_url(ats: str, board: str) -> str:
    if ats == "greenhouse":
        return f"https://job-boards.greenhouse.io/{board}"
    if ats == "lever":
        return f"https://jobs.lever.co/{board}"
    if ats == "ashby":
        return f"https://jobs.ashbyhq.com/{board}"
    if ats == "workday":
        host, _, site = workday.split_board(board)
        return f"{host}/{site}"
    return ""


def fetch_job_from_url(url: str, client: httpx.Client) -> Posting:
    info = parse_url(url)
    if info and info["job_id"]:
        return BOARDS[info["ats"]].fetch_job(info["board"], info["job_id"], client)
    if info:
        raise SourceError("That's a whole job board, not a single job. Add it on the Companies page instead.")
    return generic.fetch(url, client)


def find_boards(query: str, client: httpx.Client) -> list[dict]:
    """Find a company's job board from its name or careers-page URL.

    Returns [{'name', 'ats', 'board', 'jobs'}]. Workday sites can't be guessed from a name,
    so those need the careers-page URL.
    """
    query = query.strip()
    if re.match(r"https?://", query):
        info = parse_url(query)
        if not info:
            return []
        return [hit] if (hit := _probe(info["ats"], info["board"], client, name=None)) else []

    probes = [(ats, slug) for slug in slug_candidates(query) for ats in ("greenhouse", "lever", "ashby")]
    with ThreadPoolExecutor(max_workers=6) as pool:
        hits = [h for h in pool.map(lambda p: _probe(p[0], p[1], client, name=query), probes) if h]
    unique: dict[tuple[str, str], dict] = {}
    for hit in hits:
        unique.setdefault((hit["ats"], hit["board"]), hit)
    return sorted(unique.values(), key=lambda h: -h["jobs"])


def _probe(ats: str, board: str, client: httpx.Client, name: str | None) -> dict | None:
    try:
        if ats == "workday":
            count = workday.count_jobs(board, client)
            _, tenant, _ = workday.split_board(board)
            return {"name": name or display_name(tenant), "ats": ats, "board": board, "jobs": count}
        postings = BOARDS[ats].fetch_board(board, client)
    except (SourceError, httpx.HTTPError, ValueError):
        return None
    if not postings:
        return None
    if ats == "greenhouse":
        name = postings[0].company_name or name
    return {"name": name or display_name(board), "ats": ats, "board": board, "jobs": len(postings)}

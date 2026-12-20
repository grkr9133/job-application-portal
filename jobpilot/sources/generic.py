"""Any job page: reads schema.org JobPosting data, falling back to the page's text."""
from __future__ import annotations

import hashlib
import html as _html
import json
from urllib.parse import urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from ..textutil import clip, html_to_text
from .base import Posting, SourceError

NAME = "web"
MAX_CHARS = 40_000


def fetch(url: str, client: httpx.Client) -> Posting:
    page = ""
    try:
        r = client.get(url)
        if r.status_code < 400:
            page = r.text
    except httpx.HTTPError:
        pass
    posting = from_html(url, page) if page else None
    if posting is None or len(posting.description) < 400:
        rendered = render(url)  # many career sites build the page with JavaScript
        better = from_html(url, rendered) if rendered else None
        if better and (posting is None or len(better.description) > len(posting.description)):
            posting = better
    if posting is None or not posting.title:
        raise SourceError("Couldn't read a job posting from that page. Paste the job description instead.")
    return posting


def render(url: str) -> str:
    """Page HTML after JavaScript has run, or '' if the browser isn't available."""
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return ""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10_000)
                except Error:
                    pass
                return page.content()
            finally:
                browser.close()
    except Exception:
        return ""


def from_html(url: str, page: str) -> Posting | None:
    soup = BeautifulSoup(page, "html.parser")
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except ValueError:
            continue
        for item in _walk(data):
            types = item.get("@type")
            if "JobPosting" in (types if isinstance(types, list) else [types]):
                return _from_json_ld(url, item)

    title = _meta(soup, "og:title") or (soup.title.get_text(strip=True) if soup.title else "")
    if not title and soup.h1:
        title = soup.h1.get_text(" ", strip=True)
    company = _meta(soup, "og:site_name") or _company_from_domain(url)
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "svg", "form", "iframe"]):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = html_to_text(str(main))
    if not title and not text:
        return None
    return Posting(
        source=NAME, external_id=canonical(url), company_name=company, title=title, location="",
        url=url, apply_url=url, description=clip(text, MAX_CHARS),
    )


def manual(title: str, company: str, description: str, url: str = "", location: str = "") -> Posting:
    """A job you typed or pasted in yourself."""
    seed = url.strip() or f"{company}|{title}|{description[:200]}"
    return Posting(
        source="manual",
        external_id=hashlib.sha1(seed.encode()).hexdigest()[:16],
        company_name=company.strip() or "Unknown company",
        title=title.strip() or "Untitled role",
        location=location.strip(),
        url=url.strip(),
        apply_url=url.strip(),
        description=description.strip(),
    )


def canonical(url: str) -> str:
    u = urlparse(url.strip())
    return urlunparse((u.scheme.lower(), u.netloc.lower(), u.path.rstrip("/"), "", u.query, ""))


def _walk(data):
    if isinstance(data, list):
        for item in data:
            yield from _walk(item)
    elif isinstance(data, dict):
        yield data
        if "@graph" in data:
            yield from _walk(data["@graph"])


def _from_json_ld(url: str, item: dict) -> Posting:
    org = item.get("hiringOrganization")
    company = org.get("name") if isinstance(org, dict) else (org if isinstance(org, str) else "")
    location = _ld_location(item.get("jobLocation"))
    if item.get("jobLocationType") == "TELECOMMUTE" and "remote" not in location.lower():
        location = f"{location} (Remote)" if location else "Remote"
    return Posting(
        source=NAME,
        external_id=canonical(url),
        company_name=(company or _company_from_domain(url)).strip(),
        title=(item.get("title") or "").strip(),
        location=location,
        url=url,
        apply_url=url,
        description=clip(html_to_text(_html.unescape(item.get("description") or "")), MAX_CHARS),
        posted_at=item.get("datePosted"),
    )


def _ld_location(value) -> str:
    places = value if isinstance(value, list) else [value]
    out: list[str] = []
    for place in places:
        if not isinstance(place, dict):
            continue
        addr = place.get("address") or {}
        if isinstance(addr, str):
            out.append(addr)
            continue
        country = addr.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name")
        text = ", ".join(x for x in (addr.get("addressLocality"), addr.get("addressRegion"), country) if x)
        if text:
            out.append(text)
    return "; ".join(dict.fromkeys(out))


def _meta(soup: BeautifulSoup, prop: str) -> str:
    tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    return (tag.get("content") or "").strip() if tag else ""


def _company_from_domain(url: str) -> str:
    parts = [p for p in (urlparse(url).hostname or "").split(".") if p not in ("www", "careers", "jobs", "apply")]
    return parts[0].replace("-", " ").title() if parts else ""

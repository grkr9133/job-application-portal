"""Small text helpers shared across the app."""
from __future__ import annotations

import html as _html
import re
import unicodedata

from bs4 import BeautifulSoup, NavigableString

_BLOCK_TAGS = [
    "p", "div", "section", "article", "header", "footer", "ul", "ol", "table", "tr",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre",
]


def html_to_text(fragment: str | None) -> str:
    """Turn an HTML job description into readable plain text with bullets kept."""
    if not fragment:
        return ""
    if "&lt;" in fragment and "<" not in fragment:  # double-escaped (Greenhouse does this)
        fragment = _html.unescape(fragment)
    soup = BeautifulSoup(fragment, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert_before(NavigableString("\n• "))
        li.insert_after(NavigableString("\n"))
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before(NavigableString("\n"))
        tag.insert_after(NavigableString("\n"))

    lines = [re.sub(r"[ \t\u00a0\u200b]+", " ", line).strip() for line in soup.get_text().split("\n")]
    out: list[str] = []
    pending_bullet = False
    for line in lines:
        if line == "•":  # bullet whose text sits in a nested block on the next line
            pending_bullet = True
            continue
        if not line:
            if out and out[-1] != "":
                out.append("")
            continue
        if pending_bullet:
            line = "• " + line.lstrip("• ")
            pending_bullet = False
        # keep consecutive bullets together
        if line.startswith("• ") and len(out) >= 2 and out[-1] == "" and out[-2].startswith("• "):
            out.pop()
        out.append(line)
    return "\n".join(out).strip()


def normalize(text: str | None) -> str:
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return text.strip()


_COMPANY_SUFFIXES = {"inc", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh", "plc", "the"}


def slug_candidates(company: str) -> list[str]:
    """Likely job-board slugs for a company name: 'Scale AI' -> ['scaleai', 'scale-ai', 'scale']."""
    words = [w for w in normalize(company).split() if w not in _COMPANY_SUFFIXES]
    if not words:
        return []
    cands = ["".join(words), "-".join(words)]
    if len(words) > 1:
        cands.append(words[0])
    seen: list[str] = []
    for c in cands:
        if c and c not in seen:
            seen.append(c)
    return seen


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

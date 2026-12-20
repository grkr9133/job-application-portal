"""Decides what goes into each form field: a profile value, a file, or a question for Claude."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any, Mapping

from ..textutil import normalize

TEXTISH = {"text", "email", "tel", "url", "number", "date", "textarea", "combobox"}
PLACEHOLDER_RE = re.compile(r"^\s*(select|choose|please select|pick|--|—|none selected)\b", re.I)
CONSENT_RE = re.compile(
    r"\b(i )?(agree|consent|acknowledge|accept|certify|attest|confirm)\b|privacy (policy|notice)"
    r"|terms (and )?conditions|true and (complete|accurate|correct)|data (processing|protection)"
)
LONG_LIST = 150  # longer option lists aren't sent to Claude; its free-text answer is matched instead


@dataclass
class Plan:
    action: str  # fill | file | consent | ask | flag | skip
    value: str = ""
    source: str = ""


# (profile key, pattern for the field's label, pattern for its name/id/autocomplete[, label exclusion])
# Patterns run on normalize()d text: lowercase words separated by single spaces.
RULES: list[tuple] = [
    ("email", r"\be ?mail\b", r"\be ?mail\b"),
    ("phone", r"\b(phone|mobile|cell|telephone)\b(?!.*\b(type|country|code|extension|ext)\b)", r"\b(phone|tel|mobile)\b"),
    ("preferred_name", r"\bpreferred (first )?name\b|\bnick ?name\b|what would you like (us )?to call you",
     r"\bpreferred ?name\b"),
    ("first_name", r"\b(first|given) name\b|\bforename\b", r"\b(first ?name|given ?name|fname)\b"),
    ("last_name", r"\b(last|family) name\b|\bsurname\b", r"\b(last ?name|family ?name|lname|surname)\b"),
    ("middle_name", r"\bmiddle name\b", r"\bmiddle ?name\b"),
    ("current_company", r"\b(current|present|most recent) (company|employer)\b|^company( name)?$|^employer$"
     r"|^organi[sz]ation$", r"^org$|\borganization\b(?! title)"),
    ("current_title", r"\b(current|present|most recent) (job )?(title|role|position)\b|^(job )?title$",
     r"\borganization title\b|\bjob ?title\b"),
    ("full_name", r"^(full |legal |your |candidate s )?name$|\bfull (legal )?name\b|\blegal name\b",
     r"^name$|\bfull ?name\b|systemfield name"),
    ("linkedin", r"\blinked ?in\b", r"\blinked ?in\b"),
    ("github", r"\bgit ?hub\b", r"\bgit ?hub\b"),
    ("twitter", r"\btwitter\b|^x( handle)?$", r"\btwitter\b"),
    ("portfolio", r"\bportfolio\b|\b(personal )?web ?site\b|\bblog\b|^other (url|link|website)s?$|^urls?$",
     r"\bportfolio\b|\bwebsite\b|^url$|\burls other\b"),
    ("address", r"^(street )?address( line)?( 1)?$|\bstreet address\b", r"\baddress ?(line)? ?1\b|^address$"),
    ("postal_code", r"\b(postal|zip)( code)?\b", r"\b(postal|zip)\b"),
    ("city", r"^city$", r"^city$"),
    ("location", r"\blocation\b|\bwhere are you (currently )?(based|located)\b|\bcurrent (city|location)\b"
     r"|\bwhere do you (currently )?live\b|^city state\b", r"\blocation\b",
     r"relocat|willing|prefer|which|applying|commut|open to|hybrid|office|remote|able to"),
    ("salary", r"\bsalary\b|\b(desired|expected) (pay|compensation)\b|\bcompensation expectations?\b", r"\bsalary\b"),
    ("notice_period", r"\bnotice period\b", r"\bnotice ?period\b"),
    ("start_date", r"\bearliest start\b|\bstart date\b|\bavailable to start\b|\bwhen can you start\b",
     r"\bstart ?date\b"),
    ("pronouns", r"\bpronouns?\b", r"\bpronouns?\b"),
    ("cover_letter", r"\bcover letter\b|^additional information$|\banything else (you d like|you would like|we should)\b"
     r"|^comments?$", r"\bcover ?letter\b|^comments$"),
]
NEVER_AUTOFILL = {"middle_name", "twitter"}


def match_profile_key(field: Mapping[str, Any]) -> str | None:
    label = normalize(field.get("label"))
    ident = normalize(" ".join(field.get(k) or "" for k in ("name", "id", "autocomplete")))
    for rule in RULES:
        key, label_re, _, *exclude = rule
        if label and re.search(label_re, label) and not (exclude and re.search(exclude[0], label)):
            return key
    for rule in RULES:
        key, _, ident_re, *exclude = rule
        if ident and re.search(ident_re, ident) and not (exclude and label and re.search(exclude[0], label)):
            return key
    return None


def profile_value(key: str, profile: Mapping[str, Any]) -> str:
    p = profile
    first, last = (p.get("first_name") or "").strip(), (p.get("last_name") or "").strip()
    values = {
        "email": p.get("email"),
        "phone": p.get("phone"),
        "first_name": first,
        "last_name": last,
        "preferred_name": p.get("preferred_name") or first,
        "full_name": f"{first} {last}".strip(),
        "linkedin": p.get("linkedin"),
        "github": p.get("github"),
        "portfolio": p.get("portfolio") or p.get("github"),
        "current_company": p.get("current_company"),
        "current_title": p.get("current_title"),
        "address": p.get("address"),
        "postal_code": p.get("postal_code"),
        "city": (p.get("location") or "").split(",")[0],
        "location": p.get("location"),
        "salary": p.get("salary_expectation"),
        "notice_period": p.get("notice_period"),
        "start_date": p.get("earliest_start_date"),
        "pronouns": p.get("pronouns"),
    }
    return (values.get(key) or "").strip()


def plan_field(field: Mapping[str, Any], profile: Mapping[str, Any], materials: Any) -> Plan:
    kind = field["kind"]
    if field.get("value"):
        return Plan("skip", source="already filled")

    if kind == "file":
        hay = normalize(" ".join(field.get(k) or "" for k in ("label", "name", "id")))
        if "cover" in hay:
            if materials.cover_letter_pdf:
                return Plan("file", str(materials.cover_letter_pdf), "cover_letter")
            return Plan("flag", "attach a cover letter") if field["required"] else Plan("skip")
        if not hay or re.search(r"resume|\bcv\b|curriculum|attach|upload|file|document", hay):
            if materials.resume_pdf:
                return Plan("file", str(materials.resume_pdf), "resume")
            return Plan("flag", "attach your resume")
        return Plan("flag", "attach the requested file") if field["required"] else Plan("skip")

    if kind == "checkbox" and CONSENT_RE.search(normalize(field.get("label"))):
        return Plan("consent")

    if kind in TEXTISH:
        key = match_profile_key(field)
        if key == "cover_letter":
            if materials.cover_letter_text and kind == "textarea":
                return Plan("fill", materials.cover_letter_text, key)
            return Plan("ask") if field["required"] else Plan("skip")
        if key in NEVER_AUTOFILL:
            return Plan("ask") if field["required"] else Plan("skip")
        if key:
            value = profile_value(key, profile)
            if value:
                return Plan("fill", value, key)
    return Plan("ask")


def best_option(answer: str, options: list[str]) -> int | None:
    """Index of the option that best matches an answer, or None if nothing is close."""
    wanted = normalize(answer)
    if not wanted:
        return None
    normed = [normalize(o) for o in options]
    candidates = [i for i, o in enumerate(options) if normed[i] and not PLACEHOLDER_RE.match(o)]
    for i in candidates:
        if normed[i] == wanted:
            return i
    first_word = wanted.split()[0]
    if first_word in ("yes", "no"):
        for i in candidates:
            if normed[i].split()[0] == first_word:
                return i
    contained = [i for i in candidates if re.search(rf"\b{re.escape(normed[i])}\b", wanted)]
    if contained:
        return max(contained, key=lambda i: len(normed[i]))
    containing = [i for i in candidates if re.search(rf"\b{re.escape(wanted)}\b", normed[i])]
    if containing:
        return min(containing, key=lambda i: len(normed[i]))
    scored = [(difflib.SequenceMatcher(None, wanted, normed[i]).ratio(), i) for i in candidates]
    if scored:
        ratio, i = max(scored)
        if ratio >= 0.6:
            return i
    return None

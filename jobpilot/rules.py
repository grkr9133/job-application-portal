"""The free, no-AI mode: keyword fit scores, answers taken straight from your profile, and an optional
cover letter template. Nothing here leaves your computer and nothing is billed."""
from __future__ import annotations

import io
import re
from collections import Counter
from typing import Mapping

from . import matching
from .apply.fields import best_option
from .textutil import normalize

STOPWORDS = set("""
a about above across after again against all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each either else etc ever every few for from further
get gets getting had has have having he her here hers him his how i if in into is it its itself just less like
make makes making many may me might more most much must my need needs no nor not now of off often on once one only
or other our ours out over own per please plus rather same she should since so some such than that the their them
then there these they this those through to too under until up upon us very via was we well were what when where
which while who whom why will with within without would yet you your yours
ability able about across action actively added additional advance advanced align along apply applicant applicants
applications approach area areas around based benefit benefits best better bring build building built business
candidate candidates career careers challenge challenges change closely collaborate collaborating collaboration
collaborative colleagues come committed communicate communication communities community company companies compensation
complex confident consider consideration contribute core create creating critical culture current customer customers
daily day days deep deliver delivering demonstrated department description desire determined develop developing
development different disability discrimination diverse diversity drive driven dynamic e.g eeo effective effectively
eligible employee employees employer employment enable encouraged end energy engage ensure environment equal equity
equivalent essential etc excellent exceptional excited exciting expect expectations experience experiences expertise
fast feel field financial find focus focused following full fun function functional future gender generous global
goal goals great grow growing growth hands help helping high highly hire hiring holiday holidays hour hours how
ideal identity impact impactful important include includes including inclusion inclusive individual individuals
industry information initiatives innovative insurance interest interested job jobs join key knowledge large lead
leading learn learning level life like line local location looking love make manage marital matter meaningful meet
member members minimum mission national new nice number offer offers office one ongoing open opportunities
opportunity orientation origin outstanding paid part partner passion passionate people perform performance perks
person place plan plans plus position positions potential practices preferred previous primary priorities proactive
problem problems process processes professional program programs proud provide provides providing qualification
qualifications qualified quality race range rapidly reasonable related relevant religion remote required requirement
requirements requires resources responsibilities responsibility responsible results role roles salary scale
self sense serve set sex sexual shape skill skills solid solutions solve solving someone status strong
structure success successful support supporting system take talent talented team teams thrive time today together
tools top track type understand understanding unique united use used using value values variety veteran want way
ways we're well what's who will willing work working works world write year years you'll you're
""".split())
COUNTRIES = {
    "united states": ("united states", "u s", "us", "usa", "america", "american"),
    "canada": ("canada", "canadian"), "united kingdom": ("united kingdom", "uk", "u k", "britain", "england"),
    "india": ("india",), "germany": ("germany",), "france": ("france",), "ireland": ("ireland",),
    "netherlands": ("netherlands",), "singapore": ("singapore",), "australia": ("australia",), "japan": ("japan",),
    "spain": ("spain",), "poland": ("poland",), "israel": ("israel",), "brazil": ("brazil",), "mexico": ("mexico",),
    "switzerland": ("switzerland",), "sweden": ("sweden",), "china": ("china",), "korea": ("korea",),
}
DECLINE_RE = re.compile(r"decline|don.?t wish|do not wish|prefer not|not to (answer|disclose|say|self.?identify)"
                        r"|choose not|not specified|rather not", re.I)

# ---------------------------------------------------------------- fit score

SKILLS = """
python java javascript typescript golang rust c++ c# ruby php scala kotlin swift objective-c matlab sql bash perl
elixir haskell dart lua solidity react angular vue vue.js next.js node.js nodejs django flask fastapi
ruby on rails spring boot express.js .net graphql rest api restful grpc html css tailwind redux webpack ios android
react native flutter postgresql postgres mysql sqlite mongodb redis cassandra dynamodb elasticsearch kafka spark
hadoop airflow dbt snowflake bigquery redshift databricks etl data pipelines data warehouse data modeling pandas
numpy tableau looker power bi excel machine learning deep learning pytorch tensorflow scikit-learn nlp
computer vision llm llms generative ai reinforcement learning mlops statistics a/b testing experimentation aws gcp
azure kubernetes docker terraform ansible linux ci/cd jenkins github actions microservices distributed systems
serverless observability prometheus grafana datadog networking security devops sre product management roadmap
agile scrum jira figma user research ux design ui design seo salesforce hubspot crm sales account management b2b
saas marketing analytics financial modeling accounting gaap payments fintech compliance people management
mentoring hiring stakeholder management cross-functional system design unit testing embedded firmware fpga verilog
cad solidworks sap oracle netsuite quickbooks backend frontend full stack full-stack infrastructure cloud
data engineering data science data analysis algorithms data structures api design technical leadership
""".split("\n")
CONTRACTIONS = {"ll", "re", "ve", "s", "t", "d", "m"}
BOILERPLATE = set("""
medical dental vision coverage insurance bonding parental leave weeks pay paid pto vacation wellness health care
401k 401 retirement stipend equity salary bonus perks benefits holidays commuter lunch dinner gym visa accommodation
accommodations applicants law laws federal state statement privacy policy notice background check birth parent
parents family families fertility adoption caregivers childcare learning
""".split())
TOKEN_RE = re.compile(r"[a-z][a-z0-9+#]*(?:\.[a-z0-9]+)*[+#]*")


def _skill_list() -> list[str]:
    # One skill per space-separated token, except the multi-word skills listed here.
    multi = ["ruby on rails", "spring boot", "rest api", "react native", "data pipelines", "data warehouse",
             "data modeling", "power bi", "machine learning", "deep learning", "computer vision", "generative ai",
             "reinforcement learning", "a/b testing", "distributed systems", "github actions", "product management",
             "user research", "ux design", "ui design", "account management", "financial modeling",
             "people management", "stakeholder management", "system design", "unit testing", "full stack",
             "data engineering", "data science", "data analysis", "data structures", "api design",
             "technical leadership"]
    text = " ".join(SKILLS)
    for phrase in multi:
        text = text.replace(phrase, " ")
    return multi + [w for w in text.split() if w]


SKILL_LIST = _skill_list()
SKILL_RES = {skill: re.compile(rf"(?<![a-z0-9]){re.escape(skill)}(?![a-z0-9+#])") for skill in SKILL_LIST}


def _tokens(text: str) -> list[str]:
    return [t.rstrip(".") for t in TOKEN_RE.findall((text or "").lower().replace("\u2019", "'"))]


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _skills_in(text: str) -> Counter:
    low = (text or "").lower()
    found = Counter({skill: len(rx.findall(low)) for skill, rx in SKILL_RES.items()})
    found = +found
    # "rest api" also counts as "api"... keep only the longest skill where one contains another
    for skill in list(found):
        if any(skill != other and skill in other.split() for other in found):
            del found[skill]
    return found


def _other_terms(job: Mapping, skip: set[str], limit: int) -> list[tuple[str, str]]:
    """Frequent words from the posting's bullet points (its requirements and duties)."""
    lines = [ln for ln in (job["description"] or "").splitlines() if ln.lstrip().startswith(("•", "-", "*"))]
    text = "\n".join(lines) or job["description"] or ""
    counts: Counter = Counter()
    shown: dict[str, str] = {}
    for w in _tokens(text) + _tokens(job["title"]) * 2:
        if w in STOPWORDS or w in BOILERPLATE or w in CONTRACTIONS or w in skip or len(w) < 3 or w.isdigit():
            continue
        counts[_stem(w)] += 1
        shown.setdefault(_stem(w), w)
    return [(stem, shown[stem]) for stem, n in counts.most_common() if n >= 2][:limit]  # (match on, show as)


def _key_terms(job: Mapping) -> tuple[list[str], list[tuple[str, str]]]:
    skip = set(_tokens(job["company_name"]))
    skills = [s for s, _ in _skills_in(job["description"] + " " + job["title"]).most_common(20)]
    skill_words = {_stem(w) for s in skills for w in s.split()}
    others = [t for t in _other_terms(job, skip, 15) if t[0] not in skill_words]
    return skills, others


def _first_int(text: str) -> int | None:
    m = re.search(r"\d+", text or "")
    return int(m.group(0)) if m else None


def score_fit(job: Mapping, profile: Mapping) -> dict:
    resume = " ".join([profile.get("resume_markdown") or "", profile.get("about_me") or "",
                       profile.get("current_title") or ""]).lower()
    resume_skills = set(_skills_in(resume))
    resume_stems = {_stem(w) for w in _tokens(resume)}

    skills, others = _key_terms(job)
    found = [t for t in skills if t in resume_skills] + [w for stem, w in others if stem in resume_stems]
    missing = [t for t in skills if t not in resume_skills] + [w for stem, w in others if stem not in resume_stems]
    total = 2 * len(skills) + len(others)  # named skills and tools count double
    got = 2 * sum(t in resume_skills for t in skills) + sum(stem in resume_stems for stem, _ in others)
    coverage = got / total if total else 0.0
    terms = skills + others

    search = profile.get("search") or {}
    titles = [t for t in search.get("titles") or [] if t.strip()]
    title_ok = matching.matches({"title": job["title"], "location": ""}, {"titles": titles, "exclude": search.get("exclude")})
    score = 60 * min(1.0, coverage / 0.6) + (30 if titles and title_ok else 15 if not titles else 0)
    score += 10 if matching.matches({"title": "", "location": job["location"]}, {"locations": search.get("locations"),
                                                                               "remote_ok": search.get("remote_ok", True)}) else 0

    description = (job["description"] or "").lower()
    gaps = [f"Not in your resume: {', '.join(missing[:8])}"] if missing else []
    dealbreakers = []
    if (profile.get("needs_sponsorship") or "").lower().startswith("yes") and re.search(
            r"(unable|not able|cannot|can't|won't|will not|do not|does not|don't|not)\s+(to\s+)?(provide\s+|offer\s+)?"
            r"(visa\s+|immigration\s+)?sponsor|without (the need for )?(visa |immigration )?sponsorship"
            r"|no (visa |immigration )?sponsorship", description):
        dealbreakers.append("The posting says it can't sponsor a visa, and you need sponsorship.")
        score = min(score, 25)
    if re.search(r"\b(security clearance|ts/sci|top secret|secret clearance|active clearance)\b", description) and not \
            re.search(r"clearance|ts/sci|top secret", resume):
        dealbreakers.append("The job asks for a security clearance, which your resume doesn't mention.")
        score = min(score, 30)
    wanted_years = [int(n) for n in re.findall(r"(\d{1,2})\+?\s*(?:-\s*\d+\s*)?years?(?:\s+of)?(?:\s+\w+){0,3}\s+experience",
                                               description)]
    have = _first_int(profile.get("years_experience") or "")
    if wanted_years and have is not None and min(wanted_years) > have + 1:
        gaps.append(f"Asks for {min(wanted_years)}+ years of experience; your profile says {have}.")
        score -= 15

    score = max(0, min(100, round(score)))
    verdict = "strong" if score >= 80 else "good" if score >= 65 else "stretch" if score >= 45 else "poor"
    summary = (f"Keyword match (no AI): your resume covers {len(found)} of the {len(terms)} key terms in this posting."
               if terms else "Keyword match (no AI): the posting has no description to compare against.")
    strengths = [f"Your resume mentions {', '.join(found[:10])}"] if found else []
    if titles and title_ok:
        strengths.insert(0, "The title matches what you're looking for")
    return {"score": score, "verdict": verdict, "summary": summary, "strengths": strengths, "gaps": gaps,
            "dealbreakers": dealbreakers}


# ---------------------------------------------------------------- application questions

def _country(text: str) -> str | None:
    t = f" {normalize(text)} "
    for country, names in COUNTRIES.items():
        if any(f" {n} " in t for n in names):
            return country
    return None


def _yes_no(value: str) -> str | None:
    first = normalize(value).split()[:1]
    return {"yes": "Yes", "no": "No", "true": "Yes", "false": "No"}.get(first[0]) if first else None


def _profile_answer(q: dict, job: Mapping, profile: Mapping) -> str | None:
    text = normalize(q["question"])
    p = profile
    if re.search(r"\bpronoun", text):
        return p.get("pronouns")
    if re.search(r"\b(hispanic|latin)", text):
        return p.get("hispanic_latino")
    if re.search(r"\b(race|ethnic)", text):
        return p.get("race_ethnicity")
    if re.search(r"\bveteran", text):
        return p.get("veteran_status")
    if re.search(r"\bdisabilit", text):
        return p.get("disability_status")
    if re.search(r"\b(gender|sex)\b", text) and "orientation" not in text:
        return p.get("gender")
    if "sponsor" in text:
        return _yes_no(p.get("needs_sponsorship") or "")
    if re.search(r"\b(authori[sz]ed|eligible|right) to work\b|\bwork authori[sz]ation\b", text):
        home = _country(p.get("location") or "")
        asked = _country(q["question"]) or _country(job["location"] or "")
        if home and asked == home:
            return _yes_no(p.get("authorized_in_country") or "")
        return None
    if "relocat" in text:
        return _yes_no(p.get("willing_to_relocate") or "")
    if re.search(r"\bhow did you (hear|find|learn)\b|\bwhere did you (hear|find)\b|\breferral source\b", text):
        return p.get("how_heard")
    if re.search(r"\bsalary\b|\bcompensation (expectation|requirement)|\bdesired (pay|compensation)\b", text):
        return p.get("salary_expectation")
    if re.search(r"\bnotice period\b", text):
        return p.get("notice_period")
    if re.search(r"\b(earliest|when can you|available to) start\b|\bstart date\b", text):
        return p.get("earliest_start_date")
    # Only general experience questions: "years of Rust experience" isn't your total years.
    m = re.search(r"\byears of ([a-z ]*?)\s*(work )?experience\b", text)
    if m:
        if m.group(1).strip() in ("", "professional", "relevant", "work", "industry", "total", "full time"):
            return p.get("years_experience")
    elif re.search(r"\bhow many years\b", text) and not re.search(r"\b(with|using|of)\b", text):
        return p.get("years_experience")
    if re.search(r"\blinked ?in\b", text):
        return p.get("linkedin")
    if re.search(r"\bgit ?hub\b", text):
        return p.get("github")
    if re.search(r"\b(portfolio|personal website|website)\b", text):
        return p.get("portfolio") or p.get("github")
    if re.search(r"\bwhere are you (currently )?(based|located)\b|\bcurrent location\b|\bwhere do you live\b", text):
        return p.get("location")
    return None


def answer_questions(job: Mapping, profile: Mapping, questions: list[dict]) -> list[dict]:
    """Answers only what your profile states outright; everything else is left for you."""
    out = []
    for q in questions:
        value = (_profile_answer(q, job, profile) or "").strip()
        options = q.get("options") or []
        if value and options:
            idx = None
            if DECLINE_RE.search(value):  # forms word "decline" many ways; find theirs before guessing
                idx = next((i for i, o in enumerate(options) if DECLINE_RE.search(o)), None)
            if idx is None:
                idx = best_option(value, options)
            value = options[idx] if idx is not None else ""
        if value and "number" in q.get("type", ""):
            n = _first_int(value.replace(",", ""))
            value = str(n) if n is not None else ""
        if value and "date" in q.get("type", "") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            value = ""
        if value:
            out.append({"id": q["id"], "answer": value, "status": "answered", "reusable": False})
        else:
            out.append({"id": q["id"], "answer": "", "status": "needs_you" if q.get("required") else "skip",
                        "reusable": False})
    return out


# ---------------------------------------------------------------- cover letter and resume text

def cover_letter(job: Mapping, profile: Mapping, template: str) -> str:
    """Fill in your own cover letter template. Placeholders: {title} {company} {first_name} {last_name}
    {full_name} {current_title}."""
    if not template.strip():
        return ""
    values = {
        "title": job["title"], "company": job["company_name"], "first_name": profile.get("first_name") or "",
        "last_name": profile.get("last_name") or "", "current_title": profile.get("current_title") or "",
        "full_name": f"{profile.get('first_name') or ''} {profile.get('last_name') or ''}".strip(),
    }
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), template).strip()


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n\n".join((page.extract_text() or "").strip() for page in reader.pages).strip()

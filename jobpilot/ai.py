"""Everything JobPilot asks an AI to do: score fit, tailor resumes, write cover letters,
answer application questions and convert your resume PDF to Markdown.

Settings → AI picks who does it:
  off     free: keyword scores and answers from your profile (rules.py), no tailoring
  local   free: a model running on this computer through Ollama (local_ai.py)
  claude  paid: Claude through the Claude API, billed to your Claude Console account
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Mapping

import anthropic

from . import config, local_ai, rules
from . import profile as profile_store
from .profile import full_name

FALLBACK_BETA = "server-side-fallback-2026-07-01"
NO_CREDENTIALS = (
    "Claude isn't connected. Run `ant auth login` in a terminal, or put ANTHROPIC_API_KEY=... in the "
    ".env file, then restart JobPilot. Or choose a free option in Settings → AI."
)
NEEDS_AI = "Tailoring needs an AI. Choose Local (free) or Claude in Settings → AI."
PROVIDERS = {
    "off": "Off: free, no AI",
    "local": "Local AI on this computer: free",
    "claude": "Claude: best quality, billed per use",
}


class AIError(Exception):
    """Claude couldn't do what was asked (no credentials, refusal, network trouble...)."""


_client: Any = None


def settings(profile: Mapping | None = None) -> dict:
    p = profile if profile is not None else profile_store.load()
    return {**profile_store.DEFAULTS["ai"], **(p.get("ai") or {})}


def provider(profile: Mapping | None = None) -> str:
    mode = settings(profile).get("provider")
    return mode if mode in PROVIDERS else "off"


def configured(profile: Mapping | None = None) -> bool:
    """Whether scoring, preparing and answering can run with the chosen AI setting."""
    return claude_connected() if provider(profile) == "claude" else True


def claude_connected() -> bool:
    """Best guess, without calling the API, at whether Claude credentials are set up."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    profiles = Path(os.environ.get("ANTHROPIC_CONFIG_DIR") or Path.home() / ".config" / "anthropic")
    return profiles.is_dir() and any(profiles.iterdir())


def set_client(client: Any) -> None:
    """Swap in another client (tests use a fake one)."""
    global _client
    _client = client


def _get_client() -> Any:
    global _client
    if _client is None:
        try:
            _client = anthropic.Anthropic()  # API key, auth token or `ant auth login` profile
        except anthropic.AnthropicError as exc:
            raise AIError(NO_CREDENTIALS) from exc
    return _client


# ------------------------------------------------------------------ prompts

ROLE = """You are JobPilot, a job-search assistant working for one candidate. You judge which roles fit them, tailor their application materials and answer application-form questions on their behalf.

You are scrupulously honest. Everything you write about the candidate must be supported by their profile or resume below. Never invent or inflate employers, job titles, dates, degrees, certifications, skills, tools, metrics or achievements, and never claim experience they don't have. When information is missing, say so instead of guessing."""

RESUME_FORMAT = """# Full Name
email · phone · City, Region · linkedin.com/in/handle · github.com/handle

## Summary
Two or three sentences.

## Experience
### Job Title — Company
*City, Region · Mon YYYY – Mon YYYY*
- Achievement-focused bullet that starts with a strong verb

## Projects
### Project Name — short descriptor
- Bullet

## Education
### Degree — School
*City, Region · YYYY – YYYY*

## Skills
**Category:** item, item, item"""

FIT_TASK = """Task: judge how well the candidate fits the job below, and whether it matches what they're looking for.

Score from 0 to 100:
- 85–100 strong: meets nearly all core requirements at the right seniority.
- 70–84 good: meets most core requirements; the gaps are learnable.
- 50–69 stretch: notable gaps in required skills, experience or seniority.
- 0–49 poor: a different field or seniority, or a dealbreaker.

Dealbreakers are hard blockers: a location or work arrangement the candidate's preferences rule out, a work-authorization or sponsorship conflict, a required license, clearance or degree they lack, or seniority far from theirs. With a dealbreaker the score is at most 40.

Keep the summary to two sentences. List at most four strengths and four gaps, each a short phrase."""

TAILOR_TASK = f"""Task: write a version of the candidate's resume tailored to the job below.

- Use only facts from the master resume and profile. You may select, reorder, merge, condense and rephrase, and use the job's terminology where it accurately describes what the candidate did. Do not add skills, tools, numbers or responsibilities the master resume doesn't support.
- Lead with what this job cares about most: reorder sections and bullets, and shorten or drop material that doesn't help for this role.
- Keep every employer, job title and date range exactly as in the master resume.
- Aim for one page (about 450–650 words); use two pages only if the master resume is long and the candidate is senior.
- Write Markdown in exactly this structure (omit sections the candidate has nothing for):

{RESUME_FORMAT}

- No tables, images, HTML or commentary inside the resume.
- In `changes`, list three to six short notes on what you changed and why, so the candidate can check them."""

COVER_LETTER_TASK = """Task: write a cover letter from the candidate for the job below.

- 180–260 words in three or four short paragraphs, plain text with no Markdown.
- Start with "Dear Hiring Team," (or the hiring manager's name if the posting gives one) and end with "Sincerely," followed by the candidate's name on the next line.
- Be specific: connect two or three of the candidate's real accomplishments to the job's main needs, and mention something concrete about the role or company taken from the posting. Don't claim knowledge beyond the posting.
- Confident and warm, not generic. Avoid stock phrases such as "I am writing to express my interest", "passionate" and "dynamic".
- Output only the letter."""

ANSWER_TASK = """Task: you are filling in a job application form for the candidate. For each question, give the answer the candidate would give.

- Choice questions (types select, radio and combobox, when options are listed): answer with the exact text of one option. For type checkboxes, give every option that applies, separated by " | ". For type checkbox (a single box), answer "Yes" to tick it or "No" to leave it.
- For type date, answer as YYYY-MM-DD. For type number, answer with digits only.
- Facts about the candidate (contact details, location, work authorization, sponsorship, relocation, salary, notice period, start date, years of experience, education, languages) must come from the profile or resume. Answer yes/no screening questions truthfully from that information.
- Voluntary self-identification questions (gender, race or ethnicity, veteran status, disability, sexual orientation and the like): use the candidate's stated preference given below; where it is to decline, pick the option that declines to answer.
- Open-ended questions (for example "Why do you want to work here?" or "Describe a project you're proud of"): write a concise, specific answer in the candidate's voice, 60–150 words unless the question asks for a length, grounded in their real experience and the job posting.
- "How did you hear about us?": use the candidate's usual answer if the profile gives one, otherwise the option closest to the company's careers website.
- Legal agreements and attestations (arbitration agreements, "I certify that…" statements, background-check authorizations, signatures): answer them only if the message says the candidate allows you to, by choosing the option that agrees; otherwise set status to "needs_you". These answers are never reusable.
- Optional consents that aren't needed to apply (AI notetakers in interviews, marketing, talent-community sign-ups): if the question is required, choose the option that declines; otherwise set status to "skip".
- If the truthful answer depends on information you don't have, set status to "needs_you" and leave the answer empty. Never guess facts.
- If a question is optional and not worth answering (marketing opt-ins, a referrer's name when there is none), set status to "skip". Never opt the candidate in to marketing.
- Set reusable to true when the answer would be the same for any employer (work authorization, self-identification, salary expectation and the like), and false when it is specific to this job or company."""

CONVERT_TASK = f"""Task: convert the attached resume to Markdown.

Keep every fact and the original wording: don't summarize, improve or add anything. Use this structure, including only the sections the resume has, in its original order:

{RESUME_FORMAT}

Output only the Markdown, with no preamble and no code fences."""

FIT_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "verdict": {"type": "string", "enum": ["strong", "good", "stretch", "poor"]},
        "summary": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "gaps": {"type": "array", "items": {"type": "string"}},
        "dealbreakers": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "verdict", "summary", "strengths", "gaps", "dealbreakers"],
    "additionalProperties": False,
}

TAILOR_SCHEMA = {
    "type": "object",
    "properties": {
        "resume_markdown": {"type": "string"},
        "changes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["resume_markdown", "changes"],
    "additionalProperties": False,
}

ANSWERS_SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "answer": {"type": "string"},
                    "status": {"type": "string", "enum": ["answered", "needs_you", "skip"]},
                    "reusable": {"type": "boolean"},
                },
                "required": ["id", "answer", "status", "reusable"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["answers"],
    "additionalProperties": False,
}

_FACTS = [
    ("Preferred name", "preferred_name"), ("Email", "email"), ("Phone", "phone"), ("Location", "location"),
    ("Address", "address"), ("Postal code", "postal_code"), ("LinkedIn", "linkedin"), ("GitHub", "github"),
    ("Portfolio / website", "portfolio"), ("Pronouns", "pronouns"), ("Current title", "current_title"),
    ("Current company", "current_company"), ("Years of experience", "years_experience"),
    ("Work authorization", "work_authorization"),
    ("Legally authorized to work in the country they live in", "authorized_in_country"), ("Needs visa sponsorship", "needs_sponsorship"),
    ("Willing to relocate", "willing_to_relocate"), ("Preferred work arrangement", "work_arrangement"),
    ("Salary expectation", "salary_expectation"), ("Notice period", "notice_period"),
    ("Earliest start date", "earliest_start_date"), ("Usual answer to 'How did you hear about us?'", "how_heard"),
]
_SELF_ID = [
    ("Gender", "gender"), ("Hispanic or Latino", "hispanic_latino"), ("Race / ethnicity", "race_ethnicity"),
    ("Veteran status", "veteran_status"), ("Disability status", "disability_status"),
]


def candidate_context(profile: Mapping) -> str:
    lines = [f"Name: {full_name(profile)}"]
    lines += [f"{label}: {profile[key]}" for label, key in _FACTS if str(profile.get(key) or "").strip()]
    parts = ["<candidate_profile>", *lines, "</candidate_profile>", "", "<resume>",
             (profile.get("resume_markdown") or "(No resume provided.)").strip(), "</resume>"]
    about = (profile.get("about_me") or "").strip()
    if about:
        parts += ["", "<additional_facts>", about, "</additional_facts>"]
    return "\n".join(parts)


def job_block(job: Mapping, mode: str = "claude") -> str:
    description = job["description"] or "(No description available.)"
    if mode == "local":
        description = description[: local_ai.DESCRIPTION_CHARS]
    return (
        f"<job>\nTitle: {job['title']}\nCompany: {job['company_name']}\n"
        f"Location: {job['location'] or 'Not stated'}\nPosting: {job['url']}\n\n"
        f"{description}\n</job>"
    )


# ------------------------------------------------------------------ tasks

def score_fit(job: Mapping, profile: Mapping) -> dict:
    mode = provider(profile)
    if mode == "off":
        return rules.score_fit(job, profile)
    search = profile.get("search") or {}
    wants = [
        f"Target titles: {', '.join(search['titles'])}" if search.get("titles") else "",
        f"Target locations: {', '.join(search['locations'])}" if search.get("locations") else "",
        "Open to remote roles." if search.get("remote_ok", True) else "Not looking for remote roles.",
    ]
    content = "What the candidate is looking for:\n" + "\n".join(w for w in wants if w) + "\n\n" + job_block(job, mode)
    result = _ask(task=FIT_TASK, content=content, effort="low", schema=FIT_SCHEMA, profile=profile, mode=mode)
    result["score"] = max(0, min(100, int(result.get("score") or 0)))
    return result


def tailor_resume(job: Mapping, profile: Mapping) -> dict:
    mode = provider(profile)
    if mode == "off":
        raise AIError(NEEDS_AI)
    content = job_block(job, mode) + "\n\nWrite the tailored resume for this job."
    result = _ask(task=TAILOR_TASK, content=content, effort="high", schema=TAILOR_SCHEMA, profile=profile, mode=mode)
    result["resume_markdown"] = _strip_fences(result["resume_markdown"])
    return result


def write_cover_letter(job: Mapping, profile: Mapping) -> str:
    """With AI off, fills in your cover letter template (empty if you haven't written one)."""
    mode = provider(profile)
    if mode == "off":
        return rules.cover_letter(job, profile, settings(profile)["cover_letter_template"])
    content = job_block(job, mode) + "\n\nWrite the cover letter for this job."
    return _strip_fences(_ask(task=COVER_LETTER_TASK, content=content, effort="medium", profile=profile, mode=mode))


def answer_questions(job: Mapping, profile: Mapping, questions: list[dict], may_accept_terms: bool = False) -> list[dict]:
    """questions: [{'id', 'question', 'type', 'required', 'options'}] -> [{'id', 'answer', 'status', 'reusable'}]"""
    mode = provider(profile)
    if mode == "off":
        return rules.answer_questions(job, profile, questions)
    self_id = "\n".join(f"{label}: {profile.get(key) or 'Decline to self-identify'}" for label, key in _SELF_ID)
    terms = ("The candidate allows you to accept standard legal agreements and attestations needed to apply."
             if may_accept_terms else
             "The candidate does not allow you to accept legal agreements or attestations; leave them to them.")
    content = (
        f"Today's date: {date.today().isoformat()}\n\n"
        f"{terms}\n\n"
        f"The candidate's voluntary self-identification preferences:\n{self_id}\n\n"
        f"{job_block(job, mode)}\n\n<questions>\n{json.dumps(questions, indent=1, ensure_ascii=False)}\n</questions>\n\n"
        "Answer every question in the list, using its id."
    )
    result = _ask(task=ANSWER_TASK, content=content, effort="medium", schema=ANSWERS_SCHEMA, profile=profile,
                  mode=mode)
    return result["answers"]


def resume_pdf_to_markdown(pdf_bytes: bytes, profile: Mapping | None = None) -> str:
    mode = provider(profile)
    if mode == "off":
        return rules.pdf_text(pdf_bytes)
    if mode == "local":
        text = rules.pdf_text(pdf_bytes)
        markdown = _strip_fences(_ask(task=CONVERT_TASK, content=f"The resume's text:\n\n{text}", effort="low",
                                      profile=None, mode=mode))
        # A small model may drop parts of a long resume; keep the plain text rather than lose facts.
        return markdown if len(markdown) >= 0.7 * len(text) else text
    content = [
        {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.standard_b64encode(pdf_bytes).decode("ascii"),
            },
        },
        {"type": "text", "text": "Convert this resume to Markdown."},
    ]
    return _strip_fences(_ask(task=CONVERT_TASK, content=content, effort="low", profile=None))


# ------------------------------------------------------------------ plumbing

def _ask(*, task: str, content: Any, effort: str, profile: Mapping | None, schema: dict | None = None,
         max_tokens: int = 32000, mode: str = "claude") -> Any:
    if mode == "local":
        s = settings(profile)
        system = ROLE if profile is None else f"{ROLE}\n\n{candidate_context(profile)}"
        try:
            return local_ai.chat(f"{system}\n\n{task}", content, url=s["ollama_url"], model=s["local_model"],
                                 schema=schema)
        except local_ai.LocalAIError as exc:
            raise AIError(str(exc)) from exc
    # The role + candidate block is identical across calls, so it's cached; the task text follows it.
    system = [
        {"type": "text", "text": ROLE if profile is None else f"{ROLE}\n\n{candidate_context(profile)}",
         "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": task},
    ]
    output_config: dict = {"effort": effort}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    params: dict = dict(
        model=config.MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": content}],
        output_config=output_config,
    )
    if not config.MODEL.startswith("claude-haiku"):  # Haiku has no server-side fallback
        # If Claude declines, the API re-runs the request on Anthropic's recommended fallback model.
        params.update(betas=[FALLBACK_BETA], fallbacks="default")

    try:
        # Streamed so long, high-effort answers can't hit an HTTP timeout; the SDK assembles the message.
        with _get_client().beta.messages.stream(**params) as stream:
            response = stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise AIError(NO_CREDENTIALS) from exc
    except anthropic.PermissionDeniedError as exc:
        raise AIError(f"Your Claude account can't use {config.MODEL}: {exc.message}") from exc
    except anthropic.NotFoundError as exc:
        raise AIError(f"Claude model {config.MODEL} wasn't found: {exc.message}") from exc
    except anthropic.RateLimitError as exc:
        raise AIError("Claude's rate limit was reached. Try again in a minute.") from exc
    except anthropic.BadRequestError as exc:
        raise AIError(f"Claude rejected the request: {exc.message}") from exc
    except anthropic.APIStatusError as exc:
        raise AIError(f"Claude API error ({exc.status_code}): {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise AIError("Couldn't reach Claude. Check your internet connection.") from exc
    except (anthropic.AnthropicError, TypeError) as exc:  # e.g. no credentials found at request time
        if isinstance(exc, TypeError) and "auth" not in str(exc).lower():
            raise
        raise AIError(NO_CREDENTIALS) from exc

    if response.stop_reason == "refusal":
        raise AIError("Claude declined this request.")
    if response.stop_reason == "max_tokens":
        raise AIError("Claude's answer was cut off before it finished. Try again.")
    text = _final_text(response)
    if schema is None:
        return text
    try:
        return json.loads(text)
    except ValueError as exc:
        raise AIError("Claude returned an answer JobPilot couldn't read. Try again.") from exc


def _final_text(response: Any) -> str:
    parts: list[str] = []
    for block in response.content:
        kind = getattr(block, "type", None)
        if kind == "fallback":  # another model took over: drop the partial answer before it
            parts = []
        elif kind == "text":
            parts.append(block.text)
    return "".join(parts).strip()


def _strip_fences(text: str) -> str:
    m = re.match(r"^```[a-zA-Z]*\n(.*)\n```$", text.strip(), re.S)
    return (m.group(1) if m else text).strip()

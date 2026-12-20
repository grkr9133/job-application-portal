"""Turns resumes and cover letters into clean, ATS-friendly PDFs."""
from __future__ import annotations

import html
import re
from datetime import date
from pathlib import Path
from typing import Mapping

import markdown as md_lib

from . import config
from .profile import full_name, master_resume_pdf

RESUME_CSS = """
body { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 10.2pt; line-height: 1.38;
       color: #111; margin: 0; }
h1 { font-size: 20pt; margin: 0 0 2pt; letter-spacing: .2px; }
h1 + p { margin: 0 0 6pt; color: #333; font-size: 9.5pt; }
h2 { font-size: 10.3pt; text-transform: uppercase; letter-spacing: 1px; border-bottom: 1px solid #222;
     padding-bottom: 2pt; margin: 11pt 0 5pt; }
h3 { font-size: 10.4pt; margin: 7pt 0 0; }
h3 + p { margin: 0 0 2pt; color: #444; font-size: 9.5pt; }
ul { margin: 2pt 0 4pt; padding-left: 14pt; }
li { margin: 1.5pt 0; }
p { margin: 3pt 0; }
a { color: inherit; text-decoration: none; }
h2, h3 { page-break-after: avoid; }
li { page-break-inside: avoid; }
"""

LETTER_CSS = """
body { font-family: Georgia, "Times New Roman", serif; font-size: 11pt; line-height: 1.5; color: #111; margin: 0; }
.head h1 { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 18pt; margin: 0 0 2pt; }
.head p { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; color: #444; font-size: 9.5pt; margin: 0 0 18pt; }
.date { margin: 0 0 14pt; }
p { margin: 0 0 10pt; }
"""


def _page(title: str, css: str, body: str) -> str:
    return (
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
        f"<style>{css}</style></head><body>{body}</body></html>"
    )


def resume_html(markdown_text: str, title: str = "Resume") -> str:
    body = md_lib.markdown(markdown_text, extensions=["extra", "sane_lists"])
    return _page(title, RESUME_CSS, body)


def contact_line(profile: Mapping) -> str:
    items = [profile.get(k, "").strip() for k in ("email", "phone", "location", "linkedin", "github", "portfolio")]
    return " · ".join(i for i in items if i)


def cover_letter_html(text: str, profile: Mapping) -> str:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    body = "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in paragraphs)
    head = (
        f"<div class='head'><h1>{html.escape(full_name(profile))}</h1>"
        f"<p>{html.escape(contact_line(profile))}</p></div>"
        f"<p class='date'>{date.today().strftime('%B %-d, %Y')}</p>"
    )
    return _page("Cover letter", LETTER_CSS, head + body)


def html_to_pdf(page_html: str, out: Path, paper: str = "Letter") -> Path:
    from playwright.sync_api import sync_playwright

    out.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(page_html, wait_until="load")
            page.pdf(
                path=str(out),
                format="A4" if paper == "A4" else "Letter",
                margin={"top": "0.55in", "bottom": "0.55in", "left": "0.6in", "right": "0.6in"},
                print_background=True,
            )
        finally:
            browser.close()
    return out


def _file_stem(profile: Mapping) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", full_name(profile)).strip("_") or "Candidate"


def resume_pdf_path(job_id: int, profile: Mapping) -> Path:
    return config.job_dir(job_id) / f"{_file_stem(profile)}_Resume.pdf"


def cover_letter_pdf_path(job_id: int, profile: Mapping) -> Path:
    return config.job_dir(job_id) / f"{_file_stem(profile)}_Cover_Letter.pdf"


def render_resume(job_id: int, markdown_text: str, profile: Mapping) -> Path:
    return html_to_pdf(resume_html(markdown_text, f"{full_name(profile)} resume"), resume_pdf_path(job_id, profile),
                       profile.get("paper_size", "Letter"))


def render_cover_letter(job_id: int, text: str, profile: Mapping) -> Path:
    return html_to_pdf(cover_letter_html(text, profile), cover_letter_pdf_path(job_id, profile),
                       profile.get("paper_size", "Letter"))


def resume_for_job(job: Mapping, profile: Mapping) -> Path | None:
    """The resume to upload: the tailored one if there is one, else your uploaded PDF,
    else your master resume rendered to PDF."""
    if job["resume_md"]:
        path = resume_pdf_path(job["id"], profile)
        return path if path.exists() else render_resume(job["id"], job["resume_md"], profile)
    uploaded = master_resume_pdf(profile)
    if uploaded:
        return uploaded
    if (profile.get("resume_markdown") or "").strip():
        out = config.files_dir() / "master" / f"{_file_stem(profile)}_Resume.pdf"
        return html_to_pdf(resume_html(profile["resume_markdown"]), out, profile.get("paper_size", "Letter"))
    return None


def cover_letter_for_job(job: Mapping, profile: Mapping) -> Path | None:
    if not job["cover_letter"]:
        return None
    path = cover_letter_pdf_path(job["id"], profile)
    return path if path.exists() else render_cover_letter(job["id"], job["cover_letter"], profile)

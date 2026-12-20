"""The per-job steps: fetch details, score fit, prepare tailored materials."""
from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from typing import Mapping

from . import ai, db, documents, net
from .sources import workday


def ensure_description(conn: sqlite3.Connection, job: sqlite3.Row) -> sqlite3.Row:
    """Workday lists jobs without descriptions; fetch it the first time we need it."""
    if job["description"] or job["source"] != "workday":
        return job
    board, path = workday.split_external_id(job["external_id"])
    try:
        with net.client() as client:
            details = workday.fetch_details(board, path, client)
    except Exception as exc:  # network trouble shouldn't stop scoring entirely
        db.log(conn, "error", f"Couldn't load the job description: {exc}", job["id"])
        return job
    db.update_job(conn, job["id"], description=details["description"], apply_url=details["url"])
    return db.get_job(conn, job["id"])


def score(conn: sqlite3.Connection, job_id: int, profile: Mapping) -> dict:
    job = ensure_description(conn, db.get_job(conn, job_id))
    fit = ai.score_fit(job, profile)
    db.update_job(conn, job_id, fit_score=fit["score"], fit=json.dumps(fit))
    db.log(conn, "score", f"Fit {fit['score']}/100 ({fit['verdict']}): {fit['summary']}", job_id)
    return fit


def prepare(conn: sqlite3.Connection, job_id: int, profile: Mapping) -> None:
    """Tailor the resume and write a cover letter (in parallel), then render both to PDF.
    With AI off, the job gets your master resume and, if you wrote one, your cover letter template."""
    has_text = bool((profile.get("resume_markdown") or "").strip())
    if ai.provider(profile) == "off":
        if not (has_text or profile.get("resume_pdf")):
            raise ai.AIError("Add your resume on the Profile page first.")
        _prepare_without_ai(conn, job_id, profile)
        return
    if not has_text:
        raise ai.AIError("Add your resume on the Profile page first; JobPilot tailors it for each job.")
    job = ensure_description(conn, db.get_job(conn, job_id))
    if job["fit_score"] is None:
        score(conn, job_id, profile)
        job = db.get_job(conn, job_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        tailored = pool.submit(ai.tailor_resume, job, profile)
        letter = pool.submit(ai.write_cover_letter, job, profile)
        tailored, letter = tailored.result(), letter.result()

    db.update_job(
        conn, job_id,
        resume_md=tailored["resume_markdown"],
        resume_notes=json.dumps(tailored["changes"]),
        cover_letter=letter,
    )
    documents.render_resume(job_id, tailored["resume_markdown"], profile)
    documents.render_cover_letter(job_id, letter, profile)
    if job["status"] in ("new", "shortlisted", "needs_you"):
        db.update_job(conn, job_id, status="ready", needs=None)
    db.log(conn, "prepare", "Tailored resume and cover letter are ready", job_id)


def _prepare_without_ai(conn: sqlite3.Connection, job_id: int, profile: Mapping) -> None:
    job = ensure_description(conn, db.get_job(conn, job_id))
    if job["fit_score"] is None and (profile.get("resume_markdown") or "").strip():
        score(conn, job_id, profile)
    letter = ai.write_cover_letter(job, profile)
    if letter:
        db.update_job(conn, job_id, cover_letter=letter)
        documents.render_cover_letter(job_id, letter, profile)
    if job["status"] in ("new", "shortlisted", "needs_you"):
        db.update_job(conn, job_id, status="ready", needs=None)
    db.log(conn, "prepare", "Ready to apply with your master resume" + (" and cover letter template" if letter else ""),
           job_id)


def save_materials(conn: sqlite3.Connection, job_id: int, profile: Mapping, resume_md: str, cover_letter: str) -> None:
    """Store your edits and re-render the PDFs."""
    resume_md, cover_letter = resume_md.strip(), cover_letter.strip()
    db.update_job(conn, job_id, resume_md=resume_md or None, cover_letter=cover_letter or None)
    if resume_md:
        documents.render_resume(job_id, resume_md, profile)
    else:
        documents.resume_pdf_path(job_id, profile).unlink(missing_ok=True)
    if cover_letter:
        documents.render_cover_letter(job_id, cover_letter, profile)
    else:
        documents.cover_letter_pdf_path(job_id, profile).unlink(missing_ok=True)
    db.log(conn, "prepare", "You edited the application materials", job_id)

"""Runs one application in a real browser and records the outcome on the job."""
from __future__ import annotations

import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from .. import ai, config, db, documents
from .. import profile as profile_store
from .engine import ApplyEngine, Materials, Outcome
from .fields import plan_field


class BrowserBusy(Exception):
    pass


BUSY_MESSAGE = "An application window is already open. Finish or close it first."
_children: dict[int, subprocess.Popen] = {}  # applications this process started, so finished ones get reaped


def _lock_path() -> Path:
    return config.data_dir() / "browser.lock"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _reap() -> None:
    for pid, proc in list(_children.items()):
        if proc.poll() is not None:  # a finished child stays a zombie (and looks alive) until polled
            del _children[pid]


def _lock_owner() -> int:
    _reap()
    try:
        pid = int(_lock_path().read_text().strip() or 0)
    except (FileNotFoundError, ValueError):
        return 0
    return pid if pid and _alive(pid) else 0


def busy() -> bool:
    """True while an application browser is open (it shares one browser profile)."""
    return bool(_lock_owner())


@contextmanager
def browser_lock():
    owner = _lock_owner()
    if owner and owner != os.getpid():
        raise BrowserBusy(BUSY_MESSAGE)
    path = _lock_path()
    path.write_text(str(os.getpid()))
    try:
        yield
    finally:
        try:
            if path.read_text().strip() == str(os.getpid()):
                path.unlink()
        except FileNotFoundError:
            pass


def materials_for(job, profile: dict) -> Materials:
    return Materials(
        resume_pdf=documents.resume_for_job(job, profile),
        cover_letter_pdf=documents.cover_letter_for_job(job, profile),
        cover_letter_text=(job["cover_letter"] or "").strip(),
    )


def make_answerer(conn, job, profile: dict, may_accept_terms: bool = False):
    """Answers form questions from your saved answers first, then asks Claude for the rest."""

    def answer(questions: list[dict]) -> dict:
        results: dict = {}
        pending = []
        for q in questions:
            saved = db.get_answer(conn, db.answer_key(q["question"], q.get("options")))
            if saved:
                results[q["id"]] = {"answer": saved["answer"], "status": "answered"}
            else:
                pending.append(q)
        if pending and ai.configured(profile):
            by_id = {q["id"]: q for q in pending}
            for a in ai.answer_questions(job, profile, pending, may_accept_terms):
                q = by_id.get(a.get("id"))
                if not q:
                    continue
                results[q["id"]] = a
                text = (a.get("answer") or "").strip()
                if a.get("status") == "answered" and a.get("reusable") and text:
                    key = db.answer_key(q["question"], q.get("options"))
                    db.save_answer(conn, key, q["question"], text, "ai")
        return results

    return answer


def run(job_id: int, mode: str | None = None, headless: bool | None = None) -> Outcome:
    from playwright.sync_api import sync_playwright

    conn = db.connect()
    prof = profile_store.load()
    job = db.get_job(conn, job_id)
    if job is None:
        raise SystemExit(f"There's no job with id {job_id}.")
    settings = prof["autopilot"]
    mode = mode or settings.get("apply_mode", "review")
    if headless is None:
        headless = mode == "auto" and settings.get("headless", True)

    if not job["apply_url"]:
        return _finish(conn, job, Outcome("needs_you", needs=["This job has no application link."]))
    materials = materials_for(job, prof)
    if not materials.resume_pdf:
        return _finish(conn, job, Outcome("needs_you", needs=["Add your resume on the Profile page first."]))

    def log_line(message: str) -> None:
        print(message, flush=True)

    def confirmed() -> None:
        db.update_job(conn, job_id, status="applied", applied_at=db.now(), needs=None)
        db.log(conn, "apply", "Application submitted ✓", job_id)

    how = "JobPilot submits it" if mode == "auto" else "you review and submit"
    db.log(conn, "apply", f"Opening the application form ({how})", job_id)
    with browser_lock(), sync_playwright() as pw:
        options: dict = {"headless": headless}
        if headless:
            options["viewport"] = {"width": 1280, "height": 1000}
        else:
            options["no_viewport"] = True
        context = pw.chromium.launch_persistent_context(str(config.browser_profile_dir()), **options)
        page = context.pages[0] if context.pages else context.new_page()
        engine = ApplyEngine(
            url=job["apply_url"],
            profile=prof,
            materials=materials,
            answerer=make_answerer(conn, job, prof, may_accept_terms=mode == "auto" and bool(settings.get("allow_consent"))),
            mode=mode,
            allow_consent=bool(settings.get("allow_consent")),
            on_log=log_line,
            on_confirmed=confirmed,
        )
        try:
            outcome = engine.run(page)
        except Exception as exc:  # keep a record instead of crashing silently
            outcome = Outcome("error", filled=engine.filled, message=f"{type(exc).__name__}: {exc}"[:400])
        try:
            if not page.is_closed():
                page.screenshot(path=str(config.job_dir(job_id) / "last-apply.png"), full_page=True)
        except Exception:
            pass
        try:
            context.close()
        except Exception:
            pass
    return _finish(conn, db.get_job(conn, job_id), outcome)


def _finish(conn, job, outcome: Outcome) -> Outcome:
    job_id = job["id"]
    if outcome.status == "submitted":
        if job["status"] != "applied":
            db.update_job(conn, job_id, status="applied", applied_at=job["applied_at"] or db.now(), needs=None)
    elif outcome.status in ("needs_you", "error"):
        needs = outcome.needs or [outcome.message or "Something went wrong while applying."]
        db.update_job(conn, job_id, status="needs_you", needs="\n".join(needs))
        db.log(conn, "apply", "Needs you: " + "; ".join(needs)[:600], job_id)
    else:  # review mode: the window was closed without a confirmation page
        db.log(conn, "apply", f"Window closed after filling {outcome.filled} fields. If you submitted it, "
                              "mark the job as Applied.", job_id)
    return outcome


def _command(job_id: int, mode: str) -> list[str]:
    return [sys.executable, "-m", "jobpilot", "apply", str(job_id), "--mode", mode]


def spawn(job_id: int, mode: str) -> None:
    """Start an application in its own process (used by the web app)."""
    if busy():
        raise BrowserBusy(BUSY_MESSAGE)
    with open(config.logs_dir() / f"apply-{job_id}.log", "ab") as log:
        proc = subprocess.Popen(
            _command(job_id, mode), cwd=str(config.ROOT), stdout=log, stderr=subprocess.STDOUT, start_new_session=True
        )
    _children[proc.pid] = proc
    _lock_path().write_text(str(proc.pid))  # reserve the browser before the child starts


def run_and_wait(job_id: int, mode: str = "auto", timeout: int = 900) -> int:
    """Run an application in a child process and wait (used by autopilot, so a browser crash
    can't take the app down)."""
    with open(config.logs_dir() / f"apply-{job_id}.log", "ab") as log:
        try:
            return subprocess.run(
                _command(job_id, mode), cwd=str(config.ROOT), stdout=log, stderr=subprocess.STDOUT, timeout=timeout
            ).returncode
        except subprocess.TimeoutExpired:
            return -1


def inspect_form(url: str) -> list[dict]:
    """Open a form without filling anything and report what JobPilot would do with each field."""
    from playwright.sync_api import sync_playwright

    prof = profile_store.load()
    materials = Materials(resume_pdf=Path("resume.pdf"), cover_letter_pdf=None, cover_letter_text="")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 1000})
            engine = ApplyEngine(url=url, profile=prof, materials=materials, mode="inspect", on_log=print)
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            engine._settle(page)
            page = engine.open_form(page)
            fields = engine.scan(page)
            report = []
            for f in fields:
                plan = plan_field(f, prof, materials)
                if f["kind"] == "combobox" and plan.action == "ask":
                    f["options"] = engine._probe_options(f)
                report.append({k: f[k] for k in ("kind", "label", "required", "name", "id", "options")}
                              | {"plan": plan.action, "source": plan.source})
            return report
        finally:
            browser.close()

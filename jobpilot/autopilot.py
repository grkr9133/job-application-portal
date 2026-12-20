"""Autopilot: on a schedule, check job boards, score new matches, prepare tailored materials
and, in auto mode, submit applications, within the limits you set."""
from __future__ import annotations

import threading
import time
from typing import Callable

from . import ai, db, matching, pipeline
from . import profile as profile_store
from .apply import runner
from .sync import sync_all

Progress = Callable[[str], None]


def run_pipeline(progress: Progress = print, *, apply: bool = True) -> str:
    conn = db.connect()
    try:
        prof = profile_store.load()
        settings, search = prof["autopilot"], prof["search"]

        progress("Checking company job boards")
        results = sync_all(conn, keywords=search.get("titles"))
        new = sum(r.get("new", 0) for r in results)
        failed = sum(1 for r in results if r.get("error"))
        summary = [f"Checked {len(results)} companies: {new} new roles" + (f" ({failed} couldn't be read)" if failed else "")]

        if not ai.configured(prof):
            summary.append("Claude isn't connected, so nothing was scored (or choose a free option in Settings → AI)")
            return _done(conn, summary)
        if not (prof.get("resume_markdown") or "").strip():
            summary.append("add your resume on the Profile page to start scoring")
            return _done(conn, summary)

        to_score = [
            j for j in db.list_jobs(conn, statuses=["new", "shortlisted"], include_closed=False, order="new")
            if j["fit_score"] is None and matching.matches(j, search)
        ][: int(settings.get("max_score_per_run", 30))]
        scored = 0
        for i, job in enumerate(to_score, 1):
            progress(f"Scoring {i}/{len(to_score)}: {job['title']} at {job['company_name']}")
            try:
                pipeline.score(conn, job["id"], prof)
                scored += 1
            except ai.AIError as exc:
                db.log(conn, "error", f"Scoring stopped: {exc}", job["id"])
                break
        if scored:
            summary.append(f"scored {scored}")

        min_score = int(settings.get("min_score", 70))
        to_prepare = [
            j for j in db.list_jobs(conn, statuses=["new", "shortlisted"], include_closed=False,
                                    min_score=min_score, order="score")
            if not j["resume_md"] and not j["cover_letter"] and matching.matches(j, search)
        ][: int(settings.get("max_prepare_per_run", 10))]
        prepared = 0
        for i, job in enumerate(to_prepare, 1):
            progress(f"Tailoring {i}/{len(to_prepare)}: {job['title']} at {job['company_name']}")
            try:
                pipeline.prepare(conn, job["id"], prof)
                prepared += 1
            except ai.AIError as exc:
                db.log(conn, "error", f"Tailoring stopped: {exc}", job["id"])
                break
            except Exception as exc:  # e.g. PDF rendering; keep going with the rest
                db.log(conn, "error", f"Couldn't prepare this application: {exc}", job["id"])
        if prepared:
            summary.append(f"got {prepared} applications ready")

        if apply and settings.get("apply_mode") == "auto":
            room = int(settings.get("daily_limit", 10)) - db.applied_today(conn)
            queue = db.list_jobs(conn, status="ready", include_closed=False, min_score=min_score, order="score")
            submitted = 0
            for job in queue[: max(room, 0)]:
                if runner.busy():
                    summary.append("auto-apply paused while an application window is open")
                    break
                progress(f"Applying: {job['title']} at {job['company_name']}")
                runner.run_and_wait(job["id"], "auto")
                if db.get_job(conn, job["id"])["status"] == "applied":
                    submitted += 1
            if queue:
                summary.append(f"submitted {submitted}" + (" (daily limit reached)" if room <= 0 else ""))
        return _done(conn, summary)
    finally:
        conn.close()


def _done(conn, parts: list[str]) -> str:
    text = "; ".join(parts) + "."
    db.log(conn, "autopilot", text)
    return text


class Autopilot:
    """Runs the pipeline on a schedule in a background thread, plus one-off background tasks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_scheduled: float | None = None
        self.state = {"running": False, "task": "", "step": "", "last_result": "", "finished_at": None}

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="autopilot", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def next_run(self) -> float | None:
        settings = profile_store.load()["autopilot"]
        if not settings.get("enabled"):
            return None
        if self._last_scheduled is None:
            return time.time()
        return self._last_scheduled + self._interval(settings)

    def run_now(self) -> bool:
        return self.run_task("Autopilot run", run_pipeline)

    def run_task(self, label: str, fn: Callable[[Progress], str | None]) -> bool:
        """Run fn(progress) in the background unless something is already running."""
        with self._lock:
            if self.state["running"]:
                return False
            self.state.update(running=True, task=label, step=label)
        threading.Thread(target=self._task, args=(label, fn), name=label, daemon=True).start()
        return True

    def _task(self, label: str, fn: Callable[[Progress], str | None]) -> None:
        try:
            result = fn(self._progress) or f"{label} finished."
        except Exception as exc:
            result = f"{label} failed: {exc}"
        self.state.update(running=False, step="", last_result=result, finished_at=time.time())

    def _progress(self, step: str) -> None:
        self.state["step"] = step

    @staticmethod
    def _interval(settings: dict) -> float:
        return max(0.25, float(settings.get("sync_every_hours") or 6)) * 3600

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                settings = profile_store.load()["autopilot"]
                due = settings.get("enabled") and (
                    self._last_scheduled is None or time.time() - self._last_scheduled >= self._interval(settings)
                )
                if due and self.run_now():
                    self._last_scheduled = time.time()
            except Exception:
                pass  # a bad settings file shouldn't kill the scheduler
            self._wake.wait(60)
            self._wake.clear()

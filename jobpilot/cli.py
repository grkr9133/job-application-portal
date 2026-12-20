"""Command line: `jobpilot serve` starts the app; the other commands are for scripting and troubleshooting."""
from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser


def cmd_serve(args) -> int:
    if args.no_autopilot:
        os.environ["JOBPILOT_AUTOPILOT"] = "0"
    import uvicorn

    url = f"http://127.0.0.1:{args.port}"
    print(f"JobPilot is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.2, webbrowser.open, args=(url,)).start()
    # Bound to this computer only: the app holds your personal data and can submit applications.
    uvicorn.run("jobpilot.web.app:app", host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def cmd_sync(_args) -> int:
    from . import db
    from . import profile as profile_store
    from .sync import sync_all

    conn = db.connect()
    results = sync_all(conn, keywords=profile_store.load()["search"].get("titles"))
    if not results:
        print("You're not watching any companies yet. Add some with: jobpilot add-company NAME")
    for r in results:
        if r.get("error"):
            print(f"  {r['company']}: couldn't check ({r['error']})")
        else:
            print(f"  {r['company']}: {r['total']} open roles, {r['new']} new, {r['closed']} closed")
    return 0


def cmd_apply(args) -> int:
    from .apply import runner

    try:
        outcome = runner.run(args.job_id, mode=args.mode, headless=args.headless)
    except runner.BrowserBusy as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"Result: {outcome.status} ({outcome.filled} fields filled)")
    for need in outcome.needs:
        print(f"  needs you: {need}")
    if outcome.message:
        print(f"  {outcome.message}")
    return 0 if outcome.status in ("submitted", "filled") else 1


def cmd_autopilot(_args) -> int:
    from .autopilot import run_pipeline

    print(run_pipeline(progress=lambda step: print(f"… {step}", flush=True)))
    return 0


def cmd_inspect(args) -> int:
    from .apply import runner

    for f in runner.inspect_form(args.url):
        flag = "*" if f["required"] else " "
        options = f" [{len(f['options'])} options]" if f.get("options") else ""
        source = f" <- {f['source']}" if f.get("source") else ""
        print(f"{flag} {f['kind']:<10} {f['plan']:<7} {f['label'][:70]}{options}{source}")
    return 0


def cmd_add_company(args) -> int:
    from . import db, net
    from .sources import board_url, find_boards
    from .sync import sync_company
    from . import profile as profile_store

    with net.client() as client:
        hits = find_boards(args.query, client)
        if not hits:
            print("No Greenhouse, Lever or Ashby board found. Try the job board's link (Workday boards need one).")
            return 1
        hit = hits[0]
        conn = db.connect()
        company_id = db.add_company(conn, hit["name"], hit["ats"], hit["board"])
        result = sync_company(conn, db.get_company(conn, company_id), client,
                              profile_store.load()["search"].get("titles"))
    print(f"Watching {hit['name']} ({board_url(hit['ats'], hit['board'])}): "
          + (f"couldn't read it: {result['error']}" if result.get("error") else f"{result['total']} open roles."))
    for other in hits[1:]:
        print(f"  Also found {board_url(other['ats'], other['board'])} ({other['jobs']} roles). "
              "Add it with that link if it's the one you meant.")
    return 0


def cmd_add_job(args) -> int:
    from . import db, net
    from .sources import SourceError, fetch_job_from_url

    try:
        with net.client() as client:
            posting = fetch_job_from_url(args.url, client)
    except SourceError as exc:
        print(exc, file=sys.stderr)
        return 1
    conn = db.connect()
    job_id, is_new = db.upsert_job(conn, posting)
    conn.commit()
    print(f"{'Added' if is_new else 'Refreshed'} job {job_id}: {posting.title} at {posting.company_name}")
    return 0


def cmd_jobs(args) -> int:
    from . import db

    conn = db.connect()
    for j in db.list_jobs(conn, status=args.status, include_closed=False, order="score", limit=args.limit):
        score = "--" if j["fit_score"] is None else f"{j['fit_score']:>2}"
        print(f"{j['id']:>5}  {score}  {db.STATUSES[j['status']]:<14} {j['title'][:55]:<55} {j['company_name'][:30]}")
    return 0


def cmd_prepare(args) -> int:
    from . import ai, db, pipeline
    from . import profile as profile_store

    conn = db.connect()
    try:
        pipeline.prepare(conn, args.job_id, profile_store.load())
    except ai.AIError as exc:
        print(exc, file=sys.stderr)
        return 1
    job = db.get_job(conn, args.job_id)
    made = "Tailored resume and cover letter" if job["resume_md"] else "Cover letter" if job["cover_letter"] else ""
    where = f" {made} PDFs are in data/files/job-{args.job_id}/." if made else " It will use your master resume."
    print(f"Job {args.job_id} is ready to apply (fit {job['fit_score']}/100).{where}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobpilot", description="Your personal job application assistant.")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("serve", help="start the app in your browser (default)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    p.add_argument("--no-autopilot", action="store_true", help="don't run autopilot on a schedule")
    p.set_defaults(func=cmd_serve)

    sub.add_parser("sync", help="check every company's job board now").set_defaults(func=cmd_sync)

    p = sub.add_parser("apply", help="fill in (and in auto mode, submit) one application")
    p.add_argument("job_id", type=int)
    p.add_argument("--mode", choices=["review", "auto"], default=None,
                   help="review: you check and submit (default from Settings); auto: JobPilot submits")
    visible = p.add_mutually_exclusive_group()
    visible.add_argument("--headless", dest="headless", action="store_const", const=True, default=None)
    visible.add_argument("--headed", dest="headless", action="store_const", const=False)
    p.set_defaults(func=cmd_apply)

    sub.add_parser("autopilot", help="run one autopilot pass now (sync, score, tailor, apply)").set_defaults(func=cmd_autopilot)

    p = sub.add_parser("inspect", help="show how JobPilot reads an application form, without filling it")
    p.add_argument("url")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("add-company", help="watch a company's job board (name or board link)")
    p.add_argument("query")
    p.set_defaults(func=cmd_add_company)

    p = sub.add_parser("add-job", help="add a single job from its link")
    p.add_argument("url")
    p.set_defaults(func=cmd_add_job)

    p = sub.add_parser("jobs", help="list jobs, best fit first")
    p.add_argument("--status", choices=["new", "shortlisted", "ready", "needs_you", "applied", "interviewing",
                                        "offer", "rejected", "skipped"])
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_jobs)

    p = sub.add_parser("prepare", help="score a job, then tailor your resume and write a cover letter for it")
    p.add_argument("job_id", type=int)
    p.set_defaults(func=cmd_prepare)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        args = parser.parse_args(["serve", *(argv or [])])
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())

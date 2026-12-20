"""JobPilot's local web app (http://127.0.0.1:8765)."""
from __future__ import annotations

import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import ai, config, db, documents, local_ai, matching, net, pipeline, rules
from .. import profile as profile_store
from ..apply import runner
from ..autopilot import Autopilot
from ..sources import LABELS, SourceError, board_url, fetch_job_from_url, find_boards, generic
from ..sync import sync_all, sync_company

HERE = Path(__file__).parent
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
PROFILE_FIELDS = [
    "first_name", "last_name", "preferred_name", "email", "phone", "location", "address", "postal_code",
    "linkedin", "github", "portfolio", "pronouns", "current_company", "current_title", "years_experience",
    "work_authorization", "authorized_in_country", "needs_sponsorship", "willing_to_relocate", "work_arrangement", "salary_expectation",
    "notice_period", "earliest_start_date", "how_heard", "gender", "hispanic_latino", "race_ethnicity",
    "veteran_status", "disability_status", "about_me",
]

autopilot = Autopilot()
templates = Jinja2Templates(directory=str(HERE / "templates"))


def ago(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        then = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return str(iso)[:10]
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    seconds = max(0, (datetime.now(timezone.utc) - then).total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit} ago"
    return "just now"


def until(timestamp: float | None) -> str:
    if timestamp is None:
        return ""
    seconds = timestamp - time.time()
    if seconds <= 60:
        return "within a minute"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"in {int(seconds // size)}{unit}"
    return "within a minute"


templates.env.filters["ago"] = ago


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.environ.get("JOBPILOT_AUTOPILOT", "1") != "0":
        autopilot.start()
    yield
    autopilot.stop()


app = FastAPI(title="JobPilot", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")


@app.middleware("http")
async def local_only(request: Request, call_next):
    """JobPilot holds personal data and can submit applications, so it only answers this computer's
    own pages: other websites can't drive it through your browser."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in LOCAL_HOSTS:
        return PlainTextResponse("JobPilot only answers on localhost.", status_code=403)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin") or request.headers.get("referer")
        if origin and (urlparse(origin).hostname or "") not in LOCAL_HOSTS:
            return PlainTextResponse("Blocked a request that came from another website.", status_code=403)
    return await call_next(request)


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def render(request: Request, name: str, **ctx) -> HTMLResponse:
    base = {
        "ok": request.query_params.get("ok"),
        "err": request.query_params.get("err"),
        "statuses": db.STATUSES,
        "labels": LABELS,
        "autopilot_state": autopilot.state,
        "nav": "",
    }
    return templates.TemplateResponse(request, name, {**base, **ctx})


def go(path: str, ok: str | None = None, err: str | None = None) -> RedirectResponse:
    if not path.startswith("/") or path.startswith("//"):
        path = "/"
    params = {k: v for k, v in (("ok", ok), ("err", err)) if v}
    if params:
        anchor = ""
        if "#" in path:
            path, anchor = path.split("#", 1)
            anchor = "#" + anchor
        path += ("&" if "?" in path else "?") + urlencode(params) + anchor
    return RedirectResponse(path, status_code=303)


def _search_keywords() -> list[str]:
    return profile_store.load()["search"].get("titles") or []


def _job_or_404(conn, job_id: int):
    job = db.get_job(conn, job_id)
    if job is None:
        raise _NotFound()
    return job


class _NotFound(Exception):
    pass


@app.exception_handler(_NotFound)
async def not_found(request: Request, _exc: _NotFound):
    return go("/jobs", err="That job doesn't exist (any more).")


# ---------------------------------------------------------------- dashboard

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, conn=Depends(get_conn)):
    prof = profile_store.load()
    search = prof["search"]
    companies = db.list_companies(conn)
    setup = [
        ("Fill in your profile", not profile_store.missing_essentials(prof), "/profile"),
        ("Add your resume", bool(prof["resume_markdown"].strip()), "/profile#resume"),
        ("Choose how AI is used (free by default)", ai.configured(prof), "/settings#ai"),
        ("Say which jobs you want", bool(search.get("titles")), "/settings#search"),
        ("Pick companies to watch", bool(companies), "/companies"),
    ]
    fresh = [j for j in db.list_jobs(conn, status="new", include_closed=False, order="score", limit=600)
             if matching.matches(j, search)][:8]
    return render(
        request, "dashboard.html", nav="home", setup=setup, setup_done=all(done for _, done, _ in setup),
        counts=db.status_counts(conn),
        ready=db.list_jobs(conn, status="ready", include_closed=False, order="score", limit=8),
        needs=db.list_jobs(conn, status="needs_you", order="score", limit=8),
        fresh=fresh, activity=db.activity(conn, 25), settings=prof["autopilot"],
        applied_today=db.applied_today(conn), browser_busy=runner.busy(),
        next_run=until(autopilot.next_run()),
    )


@app.post("/autopilot/run")
def autopilot_run():
    if autopilot.run_now():
        return go("/", ok="Autopilot is running. Progress shows at the top of the page.")
    return go("/", err="Something is already running. Try again when it finishes.")


@app.get("/api/status")
def api_status():
    return JSONResponse({**autopilot.state, "browser_busy": runner.busy()})


# ---------------------------------------------------------------- jobs

@app.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request, status: str = "", q: str = "", scope: str = "match", min_score: str = "",
              sort: str = "score", closed: str = "", conn=Depends(get_conn)):
    search = profile_store.load()["search"]
    rows = db.list_jobs(
        conn, status=status or None, q=q or None, include_closed=bool(closed),
        min_score=int(min_score) if min_score.strip().isdigit() else None, order=sort,
    )
    if scope != "all":
        rows = [j for j in rows if matching.matches(j, search)]
    filters = {"status": status, "q": q, "scope": scope, "min_score": min_score, "sort": sort, "closed": closed}
    return render(request, "jobs.html", nav="jobs", jobs=rows[:300], total=len(rows), f=filters)


@app.post("/jobs/bulk")
def jobs_bulk(action: str = Form(...), ids: list[int] = Form(default=[]), back: str = Form("/jobs"),
              conn=Depends(get_conn)):
    if not ids:
        return go(back, err="Select some jobs first.")
    if action in ("new", "shortlisted", "skipped"):
        for job_id in ids:
            db.update_job(conn, job_id, status=action)
        return go(back, ok=f"Moved {len(ids)} job{'s' if len(ids) != 1 else ''} to {db.STATUSES[action]}.")
    if action == "score":
        prof = profile_store.load()
        if not ai.configured(prof):
            return go(back, err=ai.NO_CREDENTIALS)

        def task(progress):
            c = db.connect()
            try:
                done = 0
                for n, job_id in enumerate(ids, 1):
                    progress(f"Scoring {n} of {len(ids)}")
                    try:
                        pipeline.score(c, job_id, prof)
                        done += 1
                    except ai.AIError as exc:
                        return f"Scored {done}, then stopped: {exc}"
                return f"Scored {done} job{'s' if done != 1 else ''}."
            finally:
                c.close()

        if autopilot.run_task("Scoring jobs", task):
            return go(back, ok="Scoring in the background. Refresh to see scores as they arrive.")
        return go(back, err="Something is already running. Try again when it finishes.")
    return go(back, err="Unknown action.")


@app.get("/jobs/new", response_class=HTMLResponse)
def add_job_page(request: Request):
    return render(request, "add_job.html", nav="jobs")


@app.post("/jobs/new")
def add_job(url: str = Form(""), title: str = Form(""), company: str = Form(""), location: str = Form(""),
            description: str = Form(""), conn=Depends(get_conn)):
    try:
        if description.strip():
            posting = generic.manual(title, company, description, url, location)
        elif url.strip():
            with net.client() as client:
                posting = fetch_job_from_url(url.strip(), client)
        else:
            return go("/jobs/new", err="Paste a job link, or fill in the job's details.")
    except (SourceError, httpx.HTTPError) as exc:
        return go("/jobs/new", err=f"{exc} You can paste the description below instead.")
    job_id, is_new = db.upsert_job(conn, posting)
    conn.commit()
    if is_new:
        db.log(conn, "add", f"Added by you: {posting.title} at {posting.company_name}", job_id)
    return go(f"/jobs/{job_id}", ok="Job added." if is_new else "You already had this job. It's been refreshed.")


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: int, conn=Depends(get_conn)):
    job = _job_or_404(conn, job_id)
    prof = profile_store.load()
    return render(
        request, "job.html", nav="jobs", job=job,
        fit=json.loads(job["fit"]) if job["fit"] else None,
        changes=json.loads(job["resume_notes"]) if job["resume_notes"] else [],
        has_resume_pdf=documents.resume_pdf_path(job_id, prof).exists(),
        has_letter_pdf=documents.cover_letter_pdf_path(job_id, prof).exists(),
        has_shot=(config.files_dir() / f"job-{job_id}" / "last-apply.png").exists(),
        history=db.activity(conn, 40, job_id), ai_ready=ai.configured(prof), ai_mode=ai.provider(prof),
        browser_busy=runner.busy(),
        has_resume=bool(prof["resume_markdown"].strip() or prof["resume_pdf"]),
    )


@app.post("/jobs/{job_id}/status")
def set_status(job_id: int, status: str = Form(...), conn=Depends(get_conn)):
    job = _job_or_404(conn, job_id)
    if status not in db.STATUSES:
        return go(f"/jobs/{job_id}", err="Unknown status.")
    fields: dict = {"status": status}
    if status == "applied" and not job["applied_at"]:
        fields["applied_at"] = db.now()
    if status != "needs_you":
        fields["needs"] = None
    db.update_job(conn, job_id, **fields)
    db.log(conn, "status", f"You moved it to {db.STATUSES[status]}", job_id)
    return go(f"/jobs/{job_id}", ok=f"Moved to {db.STATUSES[status]}.")


@app.post("/jobs/{job_id}/notes")
def save_notes(job_id: int, notes: str = Form(""), conn=Depends(get_conn)):
    _job_or_404(conn, job_id)
    db.update_job(conn, job_id, notes=notes.strip())
    return go(f"/jobs/{job_id}", ok="Notes saved.")


@app.post("/jobs/{job_id}/score")
def score_job(job_id: int, conn=Depends(get_conn)):
    _job_or_404(conn, job_id)
    try:
        fit = pipeline.score(conn, job_id, profile_store.load())
    except ai.AIError as exc:
        return go(f"/jobs/{job_id}", err=str(exc))
    return go(f"/jobs/{job_id}", ok=f"Fit score: {fit['score']}/100.")


@app.post("/jobs/{job_id}/prepare")
def prepare_job(job_id: int, conn=Depends(get_conn)):
    _job_or_404(conn, job_id)
    try:
        pipeline.prepare(conn, job_id, profile_store.load())
    except ai.AIError as exc:
        return go(f"/jobs/{job_id}", err=str(exc))
    except Exception as exc:  # PDF rendering trouble
        return go(f"/jobs/{job_id}", err=f"Couldn't finish preparing: {exc}")
    return go(f"/jobs/{job_id}#materials", ok="Tailored resume and cover letter are ready. Check them below.")


@app.post("/jobs/{job_id}/materials")
def save_materials(job_id: int, resume_md: str = Form(""), cover_letter: str = Form(""), conn=Depends(get_conn)):
    _job_or_404(conn, job_id)
    try:
        pipeline.save_materials(conn, job_id, profile_store.load(), resume_md, cover_letter)
    except Exception as exc:
        return go(f"/jobs/{job_id}#materials", err=f"Saved, but the PDFs couldn't be rebuilt: {exc}")
    return go(f"/jobs/{job_id}#materials", ok="Saved, and the PDFs were rebuilt.")


@app.post("/jobs/{job_id}/apply")
def apply_job(job_id: int, mode: str = Form("review"), conn=Depends(get_conn)):
    job = _job_or_404(conn, job_id)
    if mode not in ("review", "auto"):
        mode = "review"
    if not job["apply_url"]:
        return go(f"/jobs/{job_id}", err="This job has no application link.")
    try:
        runner.spawn(job_id, mode)
    except runner.BrowserBusy as exc:
        return go(f"/jobs/{job_id}", err=str(exc))
    if mode == "auto":
        return go(f"/jobs/{job_id}", ok="Applying in the background. This page updates when it's done; refresh in a minute.")
    return go(f"/jobs/{job_id}", ok="A browser window is opening with the application filled in. Check it, then "
                                    "click Submit yourself. JobPilot marks the job Applied when it sees the confirmation.")


@app.get("/jobs/{job_id}/files/{kind}")
def job_file(job_id: int, kind: str, conn=Depends(get_conn)):
    _job_or_404(conn, job_id)
    prof = profile_store.load()
    paths = {
        "resume": documents.resume_pdf_path(job_id, prof),
        "cover-letter": documents.cover_letter_pdf_path(job_id, prof),
        "screenshot": config.files_dir() / f"job-{job_id}" / "last-apply.png",
    }
    path = paths.get(kind)
    if path is None or not path.exists():
        return go(f"/jobs/{job_id}", err="That file doesn't exist yet.")
    media = "image/png" if kind == "screenshot" else "application/pdf"
    return FileResponse(path, media_type=media, filename=path.name, content_disposition_type="inline")


# ---------------------------------------------------------------- companies

@app.get("/companies", response_class=HTMLResponse)
def companies_page(request: Request, conn=Depends(get_conn)):
    return _companies(request, conn)


def _companies(request: Request, conn, found: list[dict] | None = None, query: str = "") -> HTMLResponse:
    companies = db.list_companies(conn)
    urls = {c["id"]: board_url(c["ats"], c["board"]) for c in companies}
    return render(request, "companies.html", nav="companies", companies=companies, urls=urls, found=found or [],
                  query=query)


def _add_and_sync(conn, name: str, ats: str, board: str) -> str:
    company_id = db.add_company(conn, name.strip() or board, ats, board)
    with net.client() as client:
        result = sync_company(conn, db.get_company(conn, company_id), client, _search_keywords())
    if result.get("error"):
        return f"Added {name}, but its board couldn't be read: {result['error']}"
    return f"Watching {name}: {result['total']} open roles found."


@app.post("/companies/find")
def find_company(request: Request, query: str = Form(...), conn=Depends(get_conn)):
    with net.client() as client:
        hits = find_boards(query, client)
    if not hits:
        return go("/companies", err=f"Couldn't find a Greenhouse, Lever or Ashby job board for “{query}”. "
                                    "Paste the company's careers page link instead (Workday links work too).")
    if len(hits) == 1:
        h = hits[0]
        return go("/companies", ok=_add_and_sync(conn, h["name"], h["ats"], h["board"]))
    return _companies(request, conn, found=hits, query=query)


@app.post("/companies/add")
def add_company(name: str = Form(""), ats: str = Form(...), board: str = Form(...), conn=Depends(get_conn)):
    if ats not in ("greenhouse", "lever", "ashby", "workday"):
        return go("/companies", err="Unknown job board type.")
    return go("/companies", ok=_add_and_sync(conn, name, ats, board.strip()))


@app.post("/companies/sync-all")
def sync_everything():
    def task(progress):
        progress("Checking every company's job board")
        c = db.connect()
        try:
            results = sync_all(c, keywords=_search_keywords())
        finally:
            c.close()
        new = sum(r.get("new", 0) for r in results)
        return f"Checked {len(results)} companies: {new} new roles."

    if autopilot.run_task("Checking job boards", task):
        return go("/companies", ok="Checking all job boards in the background.")
    return go("/companies", err="Something is already running. Try again when it finishes.")


@app.post("/companies/{company_id}/sync")
def sync_one(company_id: int, conn=Depends(get_conn)):
    company = db.get_company(conn, company_id)
    if company is None:
        return go("/companies", err="That company isn't on your list.")
    with net.client() as client:
        result = sync_company(conn, company, client, _search_keywords())
    if result.get("error"):
        return go("/companies", err=f"{company['name']}: {result['error']}")
    return go("/companies", ok=f"{company['name']}: {result['total']} open roles, {result['new']} new.")


@app.post("/companies/{company_id}/toggle")
def toggle_company(company_id: int, conn=Depends(get_conn)):
    company = db.get_company(conn, company_id)
    if company:
        db.update_company(conn, company_id, enabled=0 if company["enabled"] else 1)
    return go("/companies")


@app.post("/companies/{company_id}/delete")
def delete_company(company_id: int, conn=Depends(get_conn)):
    company = db.get_company(conn, company_id)
    if company:
        db.delete_company(conn, company_id)
        return go("/companies", ok=f"Stopped watching {company['name']}. Jobs you'd found are still on the Jobs page.")
    return go("/companies")


# ---------------------------------------------------------------- saved answers

@app.get("/answers", response_class=HTMLResponse)
def answers_page(request: Request, conn=Depends(get_conn)):
    return render(request, "answers.html", nav="answers", answers=db.list_answers(conn))


@app.post("/answers/save")
def save_answer(key: str = Form(""), question: str = Form(...), answer: str = Form(...), conn=Depends(get_conn)):
    if not question.strip() or not answer.strip():
        return go("/answers", err="Both the question and the answer are needed.")
    db.save_answer(conn, key or db.answer_key(question), question.strip(), answer.strip(), "you")
    return go("/answers", ok="Saved. JobPilot will use this answer whenever the question comes up.")


@app.post("/answers/delete")
def delete_answer(key: str = Form(...), conn=Depends(get_conn)):
    db.delete_answer(conn, key)
    return go("/answers", ok="Deleted.")


# ---------------------------------------------------------------- profile & settings

@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request):
    prof = profile_store.load()
    return render(request, "profile.html", nav="profile", p=prof, ai_mode=ai.provider(prof),
                  has_pdf=profile_store.master_resume_pdf(prof) is not None)


@app.post("/profile")
async def save_profile(request: Request):
    form = await request.form()
    prof = profile_store.load()
    for key in PROFILE_FIELDS:
        if key in form:
            prof[key] = str(form[key]).strip()
    profile_store.save(prof)
    return go("/profile", ok="Profile saved.")


@app.post("/profile/resume-text")
def save_resume_text(resume_markdown: str = Form("")):
    prof = profile_store.load()
    prof["resume_markdown"] = resume_markdown.strip()
    profile_store.save(prof)
    return go("/profile#resume", ok="Resume saved.")


@app.post("/profile/resume-file")
async def upload_resume(file: UploadFile = File(...)):
    data = await file.read()
    if not data.startswith(b"%PDF"):
        return go("/profile#resume", err="Please upload your resume as a PDF (export it from Word or Google Docs).")
    prof = profile_store.load()
    (config.files_dir() / "master-resume.pdf").write_bytes(data)
    prof["resume_pdf"] = "master-resume.pdf"
    mode = ai.provider(prof)
    plain = "The text below was pulled straight from the PDF; tidy it up (headings, bullets) so matching works well."
    try:
        if mode == "off" or not ai.configured(prof):
            raise ai.AIError(ai.NO_CREDENTIALS)
        text = ai.resume_pdf_to_markdown(data, prof)
        who = "Claude" if mode == "claude" else "The local AI"
        note = f"{who} converted it to text below; check that nothing is missing."
    except ai.AIError:
        text, note = rules.pdf_text(data), plain
    if text.strip():
        prof["resume_markdown"] = text.strip()
    profile_store.save(prof)
    return go("/profile#resume", ok=f"Resume uploaded. {note}")


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    prof = profile_store.load()
    s = ai.settings(prof)
    return render(request, "settings.html", nav="settings", p=prof, ai=s, ai_mode=ai.provider(prof),
                  providers=ai.PROVIDERS, claude_ok=ai.claude_connected(), model=config.MODEL,
                  local=local_ai.status(s["ollama_url"], s["local_model"]))


def _lines(value: str) -> list[str]:
    return [part.strip() for part in value.replace(",", "\n").splitlines() if part.strip()]


@app.post("/settings")
async def save_settings(request: Request):
    form = await request.form()
    prof = profile_store.load()
    prof["search"] = {
        "titles": _lines(str(form.get("titles", ""))),
        "exclude": _lines(str(form.get("exclude", ""))),
        "locations": _lines(str(form.get("locations", ""))),
        "remote_ok": form.get("remote_ok") == "on",
    }
    ap = prof["autopilot"]

    def number(name: str, low: float, high: float, as_int: bool = True):
        try:
            value = float(str(form.get(name, ap[name])))
        except ValueError:
            value = ap[name]
        value = min(max(value, low), high)
        return int(value) if as_int else value

    ap.update(
        enabled=form.get("enabled") == "on",
        sync_every_hours=number("sync_every_hours", 0.25, 168, as_int=False),
        min_score=number("min_score", 0, 100),
        max_score_per_run=number("max_score_per_run", 1, 500),
        max_prepare_per_run=number("max_prepare_per_run", 0, 100),
        apply_mode="auto" if form.get("apply_mode") == "auto" else "review",
        daily_limit=number("daily_limit", 0, 100),
        headless=form.get("headless") == "on",
        allow_consent=form.get("allow_consent") == "on",
    )
    prof["paper_size"] = "A4" if form.get("paper_size") == "A4" else "Letter"
    current = ai.settings(prof)
    url = str(form.get("ollama_url", current["ollama_url"])).strip().rstrip("/")
    prof["ai"] = {
        "provider": str(form.get("ai_provider")) if form.get("ai_provider") in ai.PROVIDERS else current["provider"],
        "local_model": str(form.get("local_model", "")).strip() or current["local_model"],
        "ollama_url": url if urlparse(url).scheme in ("http", "https") else current["ollama_url"],
        "cover_letter_template": str(form.get("cover_letter_template", current["cover_letter_template"])).strip(),
    }
    profile_store.save(prof)
    return go("/settings", ok="Settings saved.")

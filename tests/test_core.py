"""Text helpers, storage, matching and syncing."""
import httpx
import pytest

from jobpilot import db, matching
from jobpilot.sources.base import Posting
from jobpilot.sync import sync_company
from jobpilot.textutil import html_to_text, normalize, slug_candidates


def posting(n: int, **extra) -> Posting:
    base = dict(source="greenhouse", external_id=f"acme/{n}", company_name="Acme", title=f"Engineer {n}",
                location="Remote", url=f"https://x/{n}", apply_url=f"https://x/{n}/apply", description=f"Job {n}")
    return Posting(**(base | extra))


# ---------------------------------------------------------------- text

def test_html_to_text_keeps_bullets_and_paragraphs():
    text = html_to_text("<h2>About</h2><p>We build&nbsp;tools.</p><ul><li><p>Python</p></li><li>SQL</li></ul><p>End</p>")
    assert text == "About\n\nWe build tools.\n\n• Python\n• SQL\n\nEnd"


def test_html_to_text_double_escaped():
    assert html_to_text("&lt;p&gt;Hi&lt;/p&gt;") == "Hi"


def test_normalize_and_slugs():
    assert normalize("  Café — Senior/Staff ") == "cafe senior staff"
    assert slug_candidates("Scale AI, Inc.") == ["scaleai", "scale-ai", "scale"]
    assert slug_candidates("Stripe") == ["stripe"]


# ---------------------------------------------------------------- storage

def test_upsert_keeps_your_edits(conn):
    job_id, new = db.upsert_job(conn, posting(1))
    assert new
    db.update_job(conn, job_id, status="shortlisted", notes="Referral from Sam", fit_score=88)
    again, new = db.upsert_job(conn, posting(1, title="Engineer 1 (updated)", description=""))
    job = db.get_job(conn, job_id)
    assert again == job_id and not new
    assert job["title"] == "Engineer 1 (updated)"
    assert job["description"] == "Job 1"  # an empty refresh doesn't wipe the description
    assert (job["status"], job["notes"], job["fit_score"]) == ("shortlisted", "Referral from Sam", 88)


def test_update_job_rejects_unknown_fields(conn):
    job_id, _ = db.upsert_job(conn, posting(1))
    with pytest.raises(ValueError):
        db.update_job(conn, job_id, **{"status = 'x'; --": 1})


def test_saved_answers_yours_win(conn):
    key = db.answer_key("Are you authorized to work in the US?", ["No", "Yes"])
    assert key == db.answer_key("Are you authorized to work in the U.S.?".replace(".", ""), ["Yes", "No"])
    db.save_answer(conn, key, "Are you authorized to work in the US?", "Yes", "you")
    db.save_answer(conn, key, "Are you authorized to work in the US?", "No", "ai")
    assert db.get_answer(conn, key)["answer"] == "Yes"


def test_status_counts_and_applied_today(conn):
    a, _ = db.upsert_job(conn, posting(1))
    b, _ = db.upsert_job(conn, posting(2))
    db.update_job(conn, b, status="applied", applied_at=db.now())
    counts = db.status_counts(conn)
    assert counts["new"] == 1 and counts["applied"] == 1 and counts["offer"] == 0
    assert db.applied_today(conn) == 1


# ---------------------------------------------------------------- matching

def test_matching_titles_and_locations():
    search = {"titles": ["ml engineer", "data scientist"], "exclude": ["staff", "manager"],
              "locations": ["new york", "austin"], "remote_ok": True}
    job = lambda title, location="New York, NY": {"title": title, "location": location}  # noqa: E731
    assert matching.matches(job("Senior ML Engineer"), search)
    assert not matching.matches(job("HTML Engineer"), search)  # "ml" isn't a word in "html"
    assert not matching.matches(job("Staff ML Engineer"), search)
    assert not matching.matches(job("ML Engineer", "London"), search)
    assert matching.matches(job("ML Engineer", "Remote - UK"), search)
    assert matching.matches(job("Data Scientist", ""), search)  # no location listed: kept
    assert not matching.matches(job("ML Engineer", "Remote"), search | {"remote_ok": False})
    assert matching.matches(job("Anything"), {})


# ---------------------------------------------------------------- syncing

def test_sync_company_adds_new_and_closes_missing(conn):
    company_id = db.add_company(conn, "Acme Inc", "greenhouse", "acme")
    listings = [[{"id": 1, "title": "A"}, {"id": 2, "title": "B"}], [{"id": 2, "title": "B"}, {"id": 3, "title": "C"}]]

    def handler(request):
        return httpx.Response(200, json={"jobs": listings[0]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    first = sync_company(conn, db.get_company(conn, company_id), client)
    assert (first["total"], first["new"], first["closed"]) == (2, 2, 0)
    listings.pop(0)
    second = sync_company(conn, db.get_company(conn, company_id), client)
    assert (second["total"], second["new"], second["closed"]) == (2, 1, 1)
    jobs = {j["title"]: j for j in db.list_jobs(conn)}
    assert jobs["A"]["closed"] == 1 and jobs["C"]["closed"] == 0
    assert jobs["C"]["company_name"] == "Acme Inc"  # your name for the company is used
    assert db.get_company(conn, company_id)["job_count"] == 2


def test_sync_errors_are_readable(conn):
    company_id = db.add_company(conn, "Busy", "lever", "busy")
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    result = sync_company(conn, db.get_company(conn, company_id), client)
    assert result["error"].startswith("The job board is limiting requests")


def test_sync_company_records_errors(conn):
    company_id = db.add_company(conn, "Gone", "greenhouse", "gone")
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404, json={})))
    result = sync_company(conn, db.get_company(conn, company_id), client)
    assert "no job board" in result["error"]
    assert db.get_company(conn, company_id)["last_error"]

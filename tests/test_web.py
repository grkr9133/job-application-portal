"""The web app: pages render, forms save, and only this computer's own pages can use it."""
import json

import pytest
from fastapi.testclient import TestClient

from jobpilot import db, profile
from jobpilot.sources.base import Posting


@pytest.fixture
def client(data_dir):
    from jobpilot.web.app import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def job_id(conn):
    company_id = db.add_company(conn, "Acme", "greenhouse", "acme")
    posting = Posting(source="greenhouse", external_id="acme/1", company_name="Acme", title="Software Engineer",
                      location="Remote", url="https://example.com/1", apply_url="https://example.com/1/apply",
                      description="Build things.", posted_at="2026-12-01T00:00:00+00:00")
    job_id, _ = db.upsert_job(conn, posting, company_id)
    conn.commit()
    db.update_job(conn, job_id, fit_score=82, fit=json.dumps({
        "score": 82, "verdict": "strong", "summary": "Good match.", "strengths": ["Python"], "gaps": ["Go"],
        "dealbreakers": []}), resume_md="# Jane Doe", resume_notes=json.dumps(["Led with Python"]),
        cover_letter="Dear Acme team,", status="needs_you", needs="Why Acme?: needs your answer")
    db.log(conn, "sync", "Acme: 1 open roles, 1 new")
    return job_id


def test_every_page_renders(client, job_id):
    for path in ["/", "/jobs", "/jobs?scope=all&status=needs_you&sort=new&min_score=50&closed=1", f"/jobs/{job_id}",
                 "/jobs/new", "/companies", "/answers", "/profile", "/settings"]:
        r = client.get(path)
        assert r.status_code == 200, path
    page = client.get(f"/jobs/{job_id}").text
    assert "Good match." in page and "Led with Python" in page and "Why Acme?: needs your answer" in page
    assert "Get set up" in client.get("/").text


def test_missing_job_redirects(client):
    r = client.get("/jobs/999", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/jobs?err=")


def test_profile_and_settings_save(client):
    client.post("/profile", data={"first_name": " Jane ", "last_name": "Doe", "needs_sponsorship": "No"})
    client.post("/settings", data={"titles": "Data Engineer, ML Engineer\nAnalytics Engineer", "min_score": "250",
                                   "apply_mode": "auto", "enabled": "on", "sync_every_hours": "0", "daily_limit": "x"})
    p = profile.load()
    assert (p["first_name"], p["needs_sponsorship"]) == ("Jane", "No")
    assert p["search"]["titles"] == ["Data Engineer", "ML Engineer", "Analytics Engineer"]
    ap = p["autopilot"]
    assert ap["enabled"] and ap["apply_mode"] == "auto"
    assert ap["min_score"] == 100 and ap["sync_every_hours"] == 0.25 and ap["daily_limit"] == 10  # clamped / kept
    assert not ap["allow_consent"]


def test_resume_upload_requires_pdf(client):
    r = client.post("/profile/resume-file", files={"file": ("resume.docx", b"PK\x03\x04", "application/octet-stream")},
                    follow_redirects=False)
    assert "err=" in r.headers["location"]


def test_job_actions(client, conn, job_id):
    client.post(f"/jobs/{job_id}/status", data={"status": "applied"})
    job = db.get_job(conn, job_id)
    assert job["status"] == "applied" and job["applied_at"] and job["needs"] is None
    client.post(f"/jobs/{job_id}/notes", data={"notes": "Recruiter: Sam"})
    assert db.get_job(conn, job_id)["notes"] == "Recruiter: Sam"
    r = client.post("/jobs/bulk", data={"action": "skipped", "ids": [str(job_id)], "back": "/jobs?scope=all"},
                    follow_redirects=False)
    assert r.headers["location"].startswith("/jobs?scope=all&ok=")
    assert db.get_job(conn, job_id)["status"] == "skipped"


def test_add_job_by_hand(client, conn):
    r = client.post("/jobs/new", data={"title": "PM", "company": "Hooli", "description": "Ship it.",
                                       "url": "https://hooli.com/jobs/1"}, follow_redirects=False)
    assert r.status_code == 303
    [job] = [j for j in db.list_jobs(conn) if j["company_name"] == "Hooli"]
    assert r.headers["location"].startswith(f"/jobs/{job['id']}")


def test_saved_answers(client, conn):
    client.post("/answers/save", data={"question": "Why Acme?", "answer": "Mission."})
    [a] = db.list_answers(conn)
    assert (a["answer"], a["source"]) == ("Mission.", "you")
    client.post("/answers/delete", data={"key": a["key"]})
    assert db.list_answers(conn) == []


def test_only_local_pages_can_use_it(client, conn, job_id):
    assert client.get("/", headers={"host": "evil.example.com"}).status_code == 403
    r = client.post(f"/jobs/{job_id}/status", data={"status": "offer"}, headers={"origin": "https://evil.example.com"})
    assert r.status_code == 403
    assert db.get_job(conn, job_id)["status"] == "needs_you"
    ok = client.post(f"/jobs/{job_id}/status", data={"status": "offer"}, headers={"origin": "http://127.0.0.1:8765"})
    assert ok.status_code == 200


def test_redirects_stay_on_site(client, job_id):
    r = client.post("/jobs/bulk", data={"action": "new", "ids": [str(job_id)], "back": "//evil.example.com/x"},
                    follow_redirects=False)
    assert r.headers["location"].startswith("/?ok=")


def test_status_api(client):
    data = client.get("/api/status").json()
    assert data["running"] is False and data["browser_busy"] is False


def test_ai_setting(client):
    assert "Ollama isn't running" in client.get("/settings").text or "Ollama is running" in client.get("/settings").text
    client.post("/settings", data={"ai_provider": "local", "local_model": "llama3.2:3b",
                                   "cover_letter_template": "Dear {company},"})
    s = profile.load()["ai"]
    assert (s["provider"], s["local_model"], s["cover_letter_template"]) == ("local", "llama3.2:3b", "Dear {company},")
    client.post("/settings", data={"ai_provider": "paid-by-someone"})
    assert profile.load()["ai"]["provider"] == "local"  # unknown choices are ignored

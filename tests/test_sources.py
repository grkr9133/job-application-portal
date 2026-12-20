import json

import httpx
import pytest

from jobpilot.sources import (
    SourceError, ashby, board_url, fetch_job_from_url, find_boards, generic, greenhouse, lever, parse_url, workday,
)


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------- Greenhouse

GH_JOB = {
    "id": 123,
    "title": " Software Engineer ",
    "company_name": "Acme",
    "location": {"name": "New York, NY"},
    "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/123",
    # Greenhouse sends the description HTML-escaped
    "content": "&lt;p&gt;Build &amp;amp; ship&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;li&gt;SQL&lt;/li&gt;&lt;/ul&gt;",
    "first_published": "2026-12-01T10:00:00-05:00",
}


def test_greenhouse_board():
    def handler(request):
        assert request.url.path == "/v1/boards/acme/jobs"
        assert request.url.params["content"] == "true"
        return httpx.Response(200, json={"jobs": [GH_JOB]})

    [p] = greenhouse.fetch_board("acme", client_for(handler))
    assert p.external_id == "acme/123"
    assert p.title == "Software Engineer"
    assert p.location == "New York, NY"
    assert p.apply_url == "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=123"
    assert "Build & ship" in p.description
    assert "• Python\n• SQL" in p.description


def test_greenhouse_unknown_board():
    with pytest.raises(SourceError):
        greenhouse.fetch_board("nope", client_for(lambda r: httpx.Response(404, json={})))


# ---------------------------------------------------------------- Lever

LEVER_POSTING = {
    "id": "0b5c3f6e-1234-4abc-9def-1234567890ab",
    "text": "Backend Engineer",
    "categories": {"location": "London", "team": "Platform"},
    "workplaceType": "remote",
    "descriptionPlain": "Work on APIs.",
    "lists": [{"text": "Requirements", "content": "<li>Go</li><li>Postgres</li>"}],
    "additionalPlain": "Benefits included.",
    "salaryRange": {"currency": "GBP", "min": 80000, "max": 100000, "interval": "per-year-salary"},
    "hostedUrl": "https://jobs.eu.lever.co/acme/0b5c3f6e-1234-4abc-9def-1234567890ab",
    "applyUrl": "https://jobs.eu.lever.co/acme/0b5c3f6e-1234-4abc-9def-1234567890ab/apply",
    "createdAt": 1764547200000,
}


def test_lever_falls_back_to_eu_host():
    def handler(request):
        if request.url.host == "api.lever.co":
            return httpx.Response(404, json={"ok": False, "error": "Document not found"})
        return httpx.Response(200, json=[LEVER_POSTING])

    [p] = lever.fetch_board("acme", client_for(handler))
    assert p.location == "London (Remote)"
    assert p.apply_url.endswith("/apply")
    assert "Requirements\n• Go\n• Postgres" in p.description
    assert "Salary range: GBP 80000–100000" in p.description
    assert p.posted_at.startswith("2025-12-01")


def test_lever_unknown_board():
    with pytest.raises(SourceError):
        lever.fetch_board("nope", client_for(lambda r: httpx.Response(404, json={"ok": False})))


# ---------------------------------------------------------------- Ashby

def test_ashby_board_skips_unlisted_and_marks_remote():
    jobs = [
        {"id": "a1", "title": "ML Engineer", "location": "San Francisco", "secondaryLocations": [{"location": "NYC"}],
         "workplaceType": "Remote", "descriptionPlain": "Models.", "jobUrl": "https://jobs.ashbyhq.com/acme/a1",
         "applyUrl": "https://jobs.ashbyhq.com/acme/a1/application", "publishedAt": "2026-12-02T00:00:00Z",
         "compensation": {"compensationTierSummary": "$200K – $250K"}, "isListed": True},
        {"id": "a2", "title": "Hidden", "location": "", "isListed": False},
    ]
    [p] = ashby.fetch_board("acme", client_for(lambda r: httpx.Response(200, json={"jobs": jobs})))
    assert p.title == "ML Engineer"
    assert p.location == "San Francisco; NYC (Remote)"
    assert p.description.endswith("Compensation: $200K – $250K")


# ---------------------------------------------------------------- Workday

def test_workday_pages_through_results(monkeypatch):
    monkeypatch.setattr(workday, "PAGE_DELAY", 0)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        offset = body["offset"]
        n = 20 if offset == 0 else 5
        posts = [{"title": f"Job {offset + i}", "externalPath": f"/job/Austin/Job_{offset + i}",
                  "locationsText": "Austin, TX", "postedOn": "Posted 3 Days Ago"} for i in range(n)]
        # Workday only reports the total on the first page
        return httpx.Response(200, json={"total": 25 if offset == 0 else 0, "jobPostings": posts})

    postings = workday.fetch_board("acme.wd5/External", client_for(handler), keywords=["engineer"])
    assert len(postings) == 25
    assert [c["offset"] for c in calls] == [0, 20]
    assert calls[0]["searchText"] == "engineer"
    first = postings[0]
    assert first.external_id == "acme.wd5/External/job/Austin/Job_0"
    assert first.url == "https://acme.wd5.myworkdayjobs.com/External/job/Austin/Job_0"
    assert first.description == ""  # fetched later, when needed
    assert first.posted_at is not None


def test_workday_waits_and_retries_when_busy(monkeypatch):
    waits = []
    monkeypatch.setattr(workday.time, "sleep", waits.append)
    replies = [httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(429),
               httpx.Response(200, json={"total": 7, "jobPostings": []})]
    assert workday.count_jobs("acme.wd5/External", client_for(lambda r: replies.pop(0))) == 7
    assert waits == [2.0, 6.0]


def test_workday_job_details():
    def handler(request):
        assert request.url.path == "/wday/cxs/acme/External/job/Austin/Job_1"
        return httpx.Response(200, json={"jobPostingInfo": {
            "title": "Engineer", "location": "Austin, TX", "jobDescription": "<p>Do things</p>",
            "externalUrl": "https://acme.wd5.myworkdayjobs.com/External/job/Austin/Job_1", "startDate": "2026-12-01"}})

    p = workday.fetch_job("acme.wd5/External", "/job/Austin/Job_1", client_for(handler))
    assert p.title == "Engineer" and p.description == "Do things" and p.posted_at == "2026-12-01"


# ---------------------------------------------------------------- URLs

@pytest.mark.parametrize("url, expected", [
    ("https://job-boards.greenhouse.io/acme/jobs/123", ("greenhouse", "acme", "123")),
    ("https://boards.greenhouse.io/embed/job_app?for=acme&token=123", ("greenhouse", "acme", "123")),
    ("https://boards.greenhouse.io/acme", ("greenhouse", "acme", None)),
    ("https://jobs.lever.co/acme/0b5c3f6e-1234-4abc-9def-1234567890ab/apply",
     ("lever", "acme", "0b5c3f6e-1234-4abc-9def-1234567890ab")),
    ("https://jobs.ashbyhq.com/Acme%20Co/0b5c3f6e-1234-4abc-9def-1234567890ab",
     ("ashby", "Acme Co", "0b5c3f6e-1234-4abc-9def-1234567890ab")),
    ("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/US-CA-Santa-Clara/Engineer_JR1",
     ("workday", "nvidia.wd5/NVIDIAExternalCareerSite", "/job/US-CA-Santa-Clara/Engineer_JR1")),
    ("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite", ("workday", "nvidia.wd5/NVIDIAExternalCareerSite", None)),
])
def test_parse_url(url, expected):
    info = parse_url(url)
    assert (info["ats"], info["board"], info["job_id"]) == expected


def test_parse_url_unknown_site():
    assert parse_url("https://example.com/careers/42") is None


def test_board_url_round_trip():
    assert board_url("workday", "nvidia.wd5/Site") == "https://nvidia.wd5.myworkdayjobs.com/Site"
    assert board_url("lever", "acme") == "https://jobs.lever.co/acme"


def test_whole_board_link_is_not_a_job():
    with pytest.raises(SourceError):
        fetch_job_from_url("https://jobs.lever.co/acme", client_for(lambda r: httpx.Response(500)))


# ---------------------------------------------------------------- finding a company's board

def test_find_boards_by_name():
    probed = []

    def handler(request):
        probed.append((request.url.host, request.url.path))
        if request.url.host == "boards-api.greenhouse.io" and request.url.path == "/v1/boards/scaleai/jobs":
            return httpx.Response(200, json={"jobs": [GH_JOB | {"company_name": "Scale AI"}, GH_JOB | {"id": 124}]})
        if request.url.host == "api.lever.co" and request.url.path == "/v0/postings/scale":
            return httpx.Response(200, json=[LEVER_POSTING])
        if request.url.host == "api.ashbyhq.com" and request.url.path.endswith("/scaleai"):
            return httpx.Response(200, json={"jobs": []})  # exists but has no jobs: not offered
        return httpx.Response(404, json={})

    hits = find_boards("Scale AI, Inc.", client_for(handler))
    assert [(h["ats"], h["board"], h["jobs"]) for h in hits] == [("greenhouse", "scaleai", 2), ("lever", "scale", 1)]
    assert hits[0]["name"] == "Scale AI"
    assert ("boards-api.greenhouse.io", "/v1/boards/scale-ai/jobs") in probed


def test_find_boards_by_link():
    def handler(request):
        return httpx.Response(200, json=[LEVER_POSTING])

    [hit] = find_boards("https://jobs.lever.co/acme", client_for(handler))
    assert hit == {"name": "Acme", "ats": "lever", "board": "acme", "jobs": 1}


# ---------------------------------------------------------------- any web page

def test_generic_reads_json_ld_graph():
    page = """<html><head><script type="application/ld+json">
    {"@context": "https://schema.org", "@graph": [
      {"@type": "Organization", "name": "Someone"},
      {"@type": "JobPosting", "title": "Data Engineer", "description": "&lt;p&gt;Pipelines &amp;amp; more&lt;/p&gt;",
       "hiringOrganization": {"@type": "Organization", "name": "Globex"},
       "jobLocation": {"@type": "Place", "address": {"addressLocality": "Austin", "addressRegion": "TX",
                        "addressCountry": {"name": "US"}}},
       "jobLocationType": "TELECOMMUTE", "datePosted": "2026-11-30"}]}
    </script></head><body>ignored</body></html>"""
    p = generic.from_html("https://careers.globex.com/jobs/9/", page)
    assert (p.title, p.company_name, p.location) == ("Data Engineer", "Globex", "Austin, TX, US (Remote)")
    assert p.description == "Pipelines & more"
    assert p.external_id == "https://careers.globex.com/jobs/9"


def test_generic_falls_back_to_page_text():
    page = """<html><head><title>QA Lead - Initech</title><meta property="og:site_name" content="Initech"></head>
    <body><nav>menu</nav><main><h1>QA Lead</h1><p>Test all the things.</p></main><footer>x</footer></body></html>"""
    p = generic.from_html("https://initech.com/jobs/qa", page)
    assert p.title == "QA Lead - Initech" and p.company_name == "Initech"
    assert "Test all the things." in p.description and "menu" not in p.description


def test_manual_job():
    p = generic.manual("  PM ", "Hooli", "Ship it.", url="https://hooli.com/jobs/1")
    q = generic.manual("PM", "Hooli", "Different text", url="https://hooli.com/jobs/1")
    assert p.title == "PM" and p.source == "manual" and p.external_id == q.external_id

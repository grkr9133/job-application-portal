"""The two free AI options: Off (rules, no AI) and Local (Ollama on this computer)."""
import json

import httpx
import pytest

from jobpilot import ai, db, local_ai, pipeline, rules
from jobpilot.sources.base import Posting

JOB = {
    "title": "Data Engineer", "company_name": "Globex", "location": "Austin, TX", "url": "https://x/1",
    "description": "We need a data engineer to build data pipelines in Python and SQL on Airflow and Spark. "
                   "You'll own data pipelines end to end. Experience with Kubernetes and Terraform is a plus.",
}


# ---------------------------------------------------------------- Off: rules

def test_keyword_score(sample_profile):
    sample_profile["search"] = {"titles": ["data engineer"], "locations": ["austin"], "remote_ok": True}
    fit = rules.score_fit(JOB, sample_profile)
    assert 40 <= fit["score"] <= 100 and fit["verdict"] in ("strong", "good", "stretch")
    assert "python" in fit["strengths"][-1] and "data pipelines" in fit["strengths"][-1]
    assert "kubernetes" in fit["gaps"][0]
    elsewhere = rules.score_fit(JOB | {"title": "Barista", "location": "Paris"}, sample_profile)
    assert elsewhere["score"] < fit["score"]


def test_keyword_score_dealbreakers(sample_profile):
    sample_profile["needs_sponsorship"] = "Yes"
    job = JOB | {"description": JOB["description"] + " We are unable to sponsor visas for this role."}
    fit = rules.score_fit(job, sample_profile)
    assert fit["score"] <= 25 and "sponsor" in fit["dealbreakers"][0]
    sample_profile.update(needs_sponsorship="No", years_experience="3")
    senior = rules.score_fit(JOB | {"description": JOB["description"] + " 8+ years of software experience."},
                             sample_profile)
    assert any("8+ years" in g for g in senior["gaps"])


def q(question, id="q", options=None, type="select", required=True):
    return {"id": id, "question": question, "options": options, "type": type, "required": required}


def test_answers_only_what_the_profile_says(sample_profile):
    sample_profile.update(needs_sponsorship="No", authorized_in_country="Yes", willing_to_relocate="Yes, anywhere",
                          how_heard="LinkedIn", years_experience="6", salary_expectation="$150,000")
    yes_no = ["Yes", "No"]
    answers = {a["id"]: a for a in rules.answer_questions(JOB, sample_profile, [
        q("Will you now or in the future require visa sponsorship?", "sponsor", yes_no),
        q("Are you legally authorized to work in the United States?", "auth", yes_no),
        q("Are you legally authorized to work in Canada?", "auth_ca", yes_no),
        q("Are you willing to relocate?", "reloc", yes_no),
        q("How did you hear about this job?", "heard", ["Company website", "LinkedIn", "Referral"]),
        q("Veteran status", "vet", ["I am a protected veteran", "I am not a protected veteran", "I don't wish to answer"]),
        q("How many years of professional experience do you have?", "years", type="number"),
        q("How many years of Rust experience do you have?", "rust", type="number"),
        q("Why do you want to work at Globex?", "why", type="textarea"),
        q("Anything else?", "else", type="textarea", required=False),
        q("Desired salary", "salary", type="text"),
    ])}
    assert answers["sponsor"]["answer"] == "No" and answers["auth"]["answer"] == "Yes"
    assert answers["reloc"]["answer"] == "Yes" and answers["heard"]["answer"] == "LinkedIn"
    assert answers["vet"]["answer"] == "I don't wish to answer"  # the default is to decline
    assert answers["years"]["answer"] == "6" and answers["salary"]["answer"] == "$150,000"
    for left in ("auth_ca", "rust", "why"):  # not stated in the profile: left for you
        assert answers[left]["status"] == "needs_you" and not answers[left]["answer"]
    assert answers["else"]["status"] == "skip"


def test_cover_letter_template(sample_profile):
    letter = rules.cover_letter(JOB, sample_profile, "Dear {company},\nI'd love the {title} role. {unknown}\n{full_name}")
    assert letter == "Dear Globex,\nI'd love the Data Engineer role. {unknown}\nJane Doe"
    assert rules.cover_letter(JOB, sample_profile, "  ") == ""


def test_off_mode_never_calls_claude(sample_profile, monkeypatch):
    monkeypatch.setattr(ai, "_get_client", lambda: pytest.fail("Claude must not be called with AI off"))
    assert ai.provider(sample_profile) == "off" and ai.configured(sample_profile)
    ai.score_fit(JOB, sample_profile)
    ai.answer_questions(JOB, sample_profile, [q("Why us?", type="textarea")])
    assert ai.write_cover_letter(JOB, sample_profile) == ""
    with pytest.raises(ai.AIError, match="Tailoring needs an AI"):
        ai.tailor_resume(JOB, sample_profile)


def test_prepare_without_ai_uses_master_resume(conn, sample_profile, monkeypatch):
    rendered = []
    monkeypatch.setattr(pipeline.documents, "render_cover_letter", lambda *a: rendered.append(a))
    sample_profile["ai"]["cover_letter_template"] = "Dear {company} team,\n{full_name}"
    job_id, _ = db.upsert_job(conn, Posting(source="manual", external_id="1", company_name="Globex",
                                            title="Data Engineer", location="Austin", url="", apply_url="https://x",
                                            description=JOB["description"]))
    pipeline.prepare(conn, job_id, sample_profile)
    job = db.get_job(conn, job_id)
    assert job["status"] == "ready" and job["fit_score"] is not None
    assert job["resume_md"] is None and job["cover_letter"] == "Dear Globex team,\nJane Doe"
    assert rendered


# ---------------------------------------------------------------- Local: Ollama

@pytest.fixture
def ollama(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(local_ai, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(wrapped)))
        return seen

    return install


def test_local_scoring(sample_profile, ollama):
    sample_profile["ai"].update(provider="local", local_model="qwen2.5:3b")
    fit = {"score": 77, "verdict": "good", "summary": "Fits.", "strengths": [], "gaps": [], "dealbreakers": []}
    seen = ollama(lambda r: httpx.Response(200, json={"message": {"role": "assistant", "content": json.dumps(fit)}}))
    assert ai.score_fit(JOB | {"description": "x" * 50_000}, sample_profile)["score"] == 77
    body = json.loads(seen[0].content)
    assert seen[0].url == "http://127.0.0.1:11434/api/chat"
    assert body["model"] == "qwen2.5:3b" and body["format"] == ai.FIT_SCHEMA and body["stream"] is False
    assert "Jane Doe" in body["messages"][0]["content"]
    assert len(body["messages"][1]["content"]) < 13_000  # long postings are trimmed for the small model


def test_local_errors_are_explained(sample_profile, ollama):
    sample_profile["ai"]["provider"] = "local"

    def refuse(request):
        raise httpx.ConnectError("refused")

    ollama(refuse)
    with pytest.raises(ai.AIError, match="isn't running"):
        ai.score_fit(JOB, sample_profile)
    ollama(lambda r: httpx.Response(404, json={"error": "model 'qwen2.5:3b' not found"}))
    with pytest.raises(ai.AIError, match="ollama pull qwen2.5:3b"):
        ai.write_cover_letter(JOB, sample_profile)


def test_local_status(ollama):
    ollama(lambda r: httpx.Response(200, json={"models": [{"name": "qwen2.5:3b"}, {"name": "llama3.2:latest"}]}))
    assert local_ai.status("http://127.0.0.1:11434", "qwen2.5:3b")["installed"]
    assert local_ai.status("http://127.0.0.1:11434", "llama3.2")["installed"]
    assert not local_ai.status("http://127.0.0.1:11434", "gemma3:4b")["installed"]

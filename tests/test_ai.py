"""The Claude calls, against a fake client (no network, no credentials needed)."""
import json
from types import SimpleNamespace

import pytest

from jobpilot import ai, config

JOB = {"title": "Data Engineer", "company_name": "Globex", "location": "Austin, TX", "url": "https://x/1",
       "description": "Build pipelines in Python."}
FIT = {"score": 140, "verdict": "strong", "summary": "Great match.", "strengths": ["Python"], "gaps": [],
       "dealbreakers": []}


def text(t):
    return SimpleNamespace(type="text", text=t)


class FakeStream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.response


class FakeClient:
    """Records each request and replies with the next canned response."""

    def __init__(self, *responses):
        self.calls = []
        self.responses = list(responses)
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **params):
        self.calls.append(params)
        return FakeStream(self.responses.pop(0))


def reply(*content, stop_reason="end_turn"):
    return SimpleNamespace(content=list(content), stop_reason=stop_reason)


@pytest.fixture(autouse=True)
def use_claude(sample_profile):
    sample_profile["ai"]["provider"] = "claude"


@pytest.fixture
def fake():
    def install(*responses):
        client = FakeClient(*responses)
        ai.set_client(client)
        return client

    yield install
    ai.set_client(None)


def test_score_fit_request(fake, sample_profile):
    client = fake(reply(text(json.dumps(FIT))))
    fit = ai.score_fit(JOB, sample_profile)
    assert fit["score"] == 100  # clamped to 0-100

    params = client.calls[0]
    assert params["model"] == config.MODEL == "claude-opus-5-5"
    assert params["betas"] == [ai.FALLBACK_BETA] and params["fallbacks"] == "default"
    assert params["output_config"]["effort"] == "low"
    assert params["output_config"]["format"] == {"type": "json_schema", "schema": ai.FIT_SCHEMA}
    assert "thinking" not in params and "temperature" not in params
    first, second = params["system"]
    assert first["cache_control"] == {"type": "ephemeral"}
    assert "Jane Doe" in first["text"] and "Built data pipelines" in first["text"]  # the cached candidate block
    assert second["text"] == ai.FIT_TASK
    assert "Data Engineer" in params["messages"][0]["content"]
    assert params["messages"][-1]["role"] == "user"  # no prefill


def test_text_after_a_fallback_is_used(fake, sample_profile):
    fallback = SimpleNamespace(type="fallback")
    fake(reply(text('{"score": 1'), fallback, text(json.dumps(FIT | {"score": 72}))))
    assert ai.score_fit(JOB, sample_profile)["score"] == 72


def test_refusal_and_truncation_raise(fake, sample_profile):
    fake(reply(stop_reason="refusal"), reply(text('{"score"'), stop_reason="max_tokens"), reply(text("not json")))
    with pytest.raises(ai.AIError, match="declined"):
        ai.score_fit(JOB, sample_profile)
    with pytest.raises(ai.AIError, match="cut off"):
        ai.score_fit(JOB, sample_profile)
    with pytest.raises(ai.AIError, match="couldn't read"):
        ai.score_fit(JOB, sample_profile)


def test_haiku_skips_fallbacks(fake, sample_profile, monkeypatch):
    monkeypatch.setattr(config, "MODEL", "claude-haiku-5-5")
    client = fake(reply(text("Dear Globex team,")))
    ai.write_cover_letter(JOB, sample_profile)
    assert "fallbacks" not in client.calls[0] and "betas" not in client.calls[0]


def test_tailor_strips_code_fences(fake, sample_profile):
    tailored = {"resume_markdown": "```markdown\n# Jane Doe\n- Python\n```", "changes": ["Led with Python"]}
    client = fake(reply(text(json.dumps(tailored))))
    result = ai.tailor_resume(JOB, sample_profile)
    assert result["resume_markdown"] == "# Jane Doe\n- Python"
    assert client.calls[0]["output_config"]["effort"] == "high"


def test_answer_questions_states_the_terms_policy(fake, sample_profile):
    answers = {"answers": [{"id": "q1", "answer": "Yes", "status": "answered", "reusable": True}]}
    client = fake(reply(text(json.dumps(answers))), reply(text(json.dumps(answers))))
    questions = [{"id": "q1", "question": "Authorized to work in the US?", "type": "select", "required": True,
                  "options": ["Yes", "No"]}]
    assert ai.answer_questions(JOB, sample_profile, questions) == answers["answers"]
    assert "does not allow you to accept" in client.calls[0]["messages"][0]["content"]
    ai.answer_questions(JOB, sample_profile, questions, may_accept_terms=True)
    assert "allows you to accept" in client.calls[1]["messages"][0]["content"]


def test_resume_pdf_is_sent_as_a_document(fake, sample_profile):
    client = fake(reply(text("# Jane Doe")))
    assert ai.resume_pdf_to_markdown(b"%PDF-1.4 fake", sample_profile) == "# Jane Doe"
    block = client.calls[0]["messages"][0]["content"][0]
    assert block["type"] == "document" and block["source"]["media_type"] == "application/pdf"
    assert len(client.calls[0]["system"]) == 2 and "Jane" not in client.calls[0]["system"][0]["text"]


def test_api_errors_become_friendly(fake, sample_profile):
    import anthropic
    import httpx

    class Failing(FakeClient):
        def _stream(self, **params):
            request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)

    ai.set_client(Failing())
    with pytest.raises(ai.AIError, match="rate limit"):
        ai.score_fit(JOB, sample_profile)

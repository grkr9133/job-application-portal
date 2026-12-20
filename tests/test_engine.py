"""The form filler, end to end, in a real (headless) browser against local test forms."""
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from jobpilot.apply.engine import ApplyEngine, Materials

sync_api = pytest.importorskip("playwright.sync_api")

APPLY_FORM = """<!doctype html><html><head><title>Apply</title></head><body>
<h1>Software Engineer at Globex</h1>
<form action="thanks.html" method="get">
  <label for="fn">First Name *</label><input id="fn" name="first_name" required>
  <label for="ln">Last Name *</label><input id="ln" name="last_name" required>
  <label for="em">Email *</label><input id="em" name="email" type="email" required>
  <label for="ph">Phone</label><input id="ph" name="phone" type="tel">
  <label for="li">LinkedIn Profile</label><input id="li" name="linkedin">
  <label for="resume">Resume/CV *</label><input id="resume" name="resume" type="file" required>
  <label for="auth">Are you legally authorized to work in the United States? *</label>
  <select id="auth" name="auth" required><option value="">Select...</option><option>Yes</option><option>No</option></select>
  <fieldset><legend>Will you now or in the future require visa sponsorship? *</legend>
    <label><input type="radio" name="sponsor" value="yes" required> Yes</label>
    <label><input type="radio" name="sponsor" value="no"> No</label>
  </fieldset>
  <label for="why">Why do you want to work at Globex? *</label><textarea id="why" name="why" required></textarea>
  <label><input type="checkbox" name="privacy" required> I acknowledge that I have read the privacy policy *</label>
  <button type="submit">Submit application</button>
</form></body></html>"""

THANKS = "<!doctype html><html><body><h1>Thank you for applying!</h1><p>We'll be in touch.</p></body></html>"

TWO_STEP = """<!doctype html><html><body>
<form action="thanks.html" method="get">
  <div id="one">
    <label for="fn">First name</label><input id="fn" name="first_name" required>
    <label for="em">Email</label><input id="em" name="email" type="email" required>
    <label for="ph">Phone</label><input id="ph" name="phone" required>
    <button type="button" onclick="document.getElementById('one').hidden = true; document.getElementById('two').hidden = false">Next</button>
  </div>
  <div id="two" hidden>
    <label for="yrs">How many years of Python experience do you have?</label><input id="yrs" name="years" type="number" required>
    <button type="submit">Submit</button>
  </div>
</form></body></html>"""

SIGN_IN = """<!doctype html><html><body><h1>Sign in to apply</h1>
<label for="u">Email</label><input id="u" name="u" type="email">
<label for="p">Password</label><input id="p" name="p" type="password">
<button>Sign in</button></body></html>"""


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as exc:  # browsers not installed: `playwright install chromium`
            pytest.skip(f"Chromium isn't available: {exc}")
        yield b
        b.close()


@pytest.fixture
def site(tmp_path):
    for name, body in (("apply.html", APPLY_FORM), ("thanks.html", THANKS), ("steps.html", TWO_STEP),
                       ("signin.html", SIGN_IN)):
        (tmp_path / name).write_text(body)
    resume = tmp_path / "Jane_Doe_Resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n% test resume\n")
    return tmp_path


def answerer(log):
    def answer(questions):
        log.extend(questions)
        replies = {
            "authorized": "Yes",
            "sponsorship": "No",
            "why do you want": "I want to build data tools for Globex.",
            "years of python": "6 years",
        }
        out = {}
        for q in questions:
            text = next((a for k, a in replies.items() if k in q["question"].lower()), None)
            out[q["id"]] = {"answer": text or "", "status": "answered" if text else "needs_you"}
        return out

    return answer


def engine(site, profile, mode, page_name="apply.html", asked=None, **kw):
    return ApplyEngine(
        url=(site / page_name).as_uri(), profile=profile,
        materials=Materials(resume_pdf=site / "Jane_Doe_Resume.pdf"),
        answerer=answerer(asked if asked is not None else []), mode=mode, **kw,
    )


def test_auto_mode_fills_and_submits(browser, site, sample_profile):
    page = browser.new_page()
    asked, confirmed = [], []
    outcome = engine(site, sample_profile, "auto", asked=asked, allow_consent=True,
                     on_confirmed=lambda: confirmed.append(True)).run(page)
    assert outcome.status == "submitted", outcome
    assert confirmed == [True]
    sent = parse_qs(urlparse(page.url).query)
    assert sent["first_name"] == ["Jane"] and sent["last_name"] == ["Doe"]
    assert sent["email"] == ["jane@example.com"] and sent["linkedin"] == [sample_profile["linkedin"]]
    assert sent["auth"] == ["Yes"] and sent["sponsor"] == ["no"] and sent["privacy"] == ["on"]
    assert sent["why"] == ["I want to build data tools for Globex."]
    assert sent["resume"] == ["Jane_Doe_Resume.pdf"]
    # Only the questions the profile can't answer went to the answerer, with their options.
    questions = {q["question"]: q for q in asked}
    assert set(questions) == {
        "Are you legally authorized to work in the United States?",
        "Will you now or in the future require visa sponsorship?",
        "Why do you want to work at Globex?",
    }
    assert questions["Are you legally authorized to work in the United States?"]["options"] == ["Yes", "No"]
    page.close()


def test_auto_mode_stops_for_agreements_unless_allowed(browser, site, sample_profile):
    page = browser.new_page()
    outcome = engine(site, sample_profile, "auto").run(page)
    assert outcome.status == "needs_you"
    assert any("privacy policy" in n and "tick this yourself" in n for n in outcome.needs)
    assert page.url.endswith("apply.html")  # nothing was submitted
    page.close()


def test_auto_mode_handles_multi_step_forms(browser, site, sample_profile):
    page = browser.new_page()
    outcome = engine(site, sample_profile, "auto", page_name="steps.html").run(page)
    assert outcome.status == "submitted", outcome
    assert parse_qs(urlparse(page.url).query)["years"] == ["6"]
    page.close()


def test_auto_mode_never_types_passwords(browser, site, sample_profile):
    page = browser.new_page()
    outcome = engine(site, sample_profile, "auto", page_name="signin.html").run(page)
    assert outcome.status == "needs_you" and "Sign in" in outcome.needs[0]
    assert page.input_value("#p") == ""
    page.close()


def test_review_mode_fills_but_leaves_submitting_to_you(browser, site, sample_profile):
    page = browser.new_page()
    e = engine(site, sample_profile, "review", max_minutes=0.03)
    outcome = e.run(page)  # returns after max_minutes, as if the window had been left open
    assert outcome.status == "filled"
    assert page.url.endswith("apply.html")
    assert page.input_value("#fn") == "Jane" and page.input_value("#auth") == "Yes"
    assert page.is_checked('input[name="sponsor"][value="no"]')
    assert not page.is_checked('input[name="privacy"]')  # agreements are yours to tick
    assert any("privacy policy" in n for n in outcome.needs)
    assert page.locator("#jobpilot-banner").count() == 1
    # You click Submit: JobPilot recognises the confirmation page.
    page.check('input[name="privacy"]')
    page.click("text=Submit application")
    page.wait_for_url("**/thanks.html**")
    assert e._confirmed_now(page)
    page.close()

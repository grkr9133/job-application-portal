"""Deciding what goes in each form field."""
from pathlib import Path

import pytest

from jobpilot.apply.engine import Materials
from jobpilot.apply.fields import best_option, match_profile_key, plan_field

MATERIALS = Materials(resume_pdf=Path("/r/Jane_Doe_Resume.pdf"), cover_letter_pdf=Path("/r/Jane_Doe_Cover_Letter.pdf"),
                      cover_letter_text="Dear team, ...")


def field(label="", kind="text", required=False, name="", id="", value="", options=None, autocomplete=""):
    return {"label": label, "kind": kind, "required": required, "name": name, "id": id, "value": value,
            "options": options or [], "autocomplete": autocomplete, "placeholder": ""}


@pytest.mark.parametrize("f, key", [
    (field("First Name"), "first_name"),
    (field("Legal last name"), "last_name"),
    (field("Email address"), "email"),
    (field("Phone number"), "phone"),
    (field("Phone country code"), None),
    (field("Preferred first name"), "preferred_name"),
    (field("Full name"), "full_name"),
    (field("LinkedIn Profile"), "linkedin"),
    (field("", name="urls[GitHub]"), "github"),
    (field("Website"), "portfolio"),
    (field("Current company"), "current_company"),
    (field("", name="org"), "current_company"),
    (field("Location (City)"), "location"),
    (field("Are you willing to relocate to our office location?"), None),
    (field("What are your salary expectations?"), "salary"),
    (field("Cover Letter", kind="textarea"), "cover_letter"),
    (field("Why do you want to work here?"), None),
])
def test_profile_key(f, key):
    assert match_profile_key(f) == key


def test_plans(sample_profile):
    plan = lambda f: plan_field(f, sample_profile, MATERIALS)  # noqa: E731
    assert (plan(field("First Name")).action, plan(field("First Name")).value) == ("fill", "Jane")
    assert plan(field("First Name", value="Janet")).action == "skip"  # never overwrite what's there
    assert plan(field("City")).value == "Austin"
    assert plan(field("Website")).value == sample_profile["github"]  # falls back to GitHub

    resume = plan(field("Resume/CV", kind="file", required=True))
    assert (resume.action, resume.value) == ("file", str(MATERIALS.resume_pdf))
    assert plan(field("Cover letter", kind="file")).value == str(MATERIALS.cover_letter_pdf)
    assert plan(field("", kind="file")).action == "file"  # an unlabelled upload is the resume
    assert plan(field("Writing sample", kind="file")).action == "skip"
    assert plan(field("Writing sample", kind="file", required=True)).action == "flag"

    assert plan(field("Cover letter", kind="textarea")).value == "Dear team, ..."
    assert plan(field("Cover letter", kind="text")).action == "skip"  # a one-line box can't hold a letter
    assert plan(field("Middle name", required=True)).action == "ask"  # never guessed from the profile

    consent = field("I acknowledge that I have read the privacy policy", kind="checkbox", required=True)
    assert plan(consent).action == "consent"
    assert plan(field("Are you authorized to work in the US?", kind="select", options=["Yes", "No"])).action == "ask"


def test_plan_without_materials(sample_profile):
    bare = Materials(resume_pdf=None)
    assert plan_field(field("Resume", kind="file", required=True), sample_profile, bare).action == "flag"
    assert plan_field(field("Cover letter", kind="file"), sample_profile, bare).action == "skip"
    assert plan_field(field("Cover letter", kind="textarea", required=True), sample_profile, bare).action == "ask"


@pytest.mark.parametrize("answer, options, expected", [
    ("Yes", ["Select...", "Yes", "No"], 1),
    ("No", ["Yes, I am authorized", "No, I am not authorized"], 1),
    ("yes - I will need sponsorship", ["Yes", "No"], 0),
    ("United States", ["United Kingdom", "United States of America", "Canada"], 1),
    ("I am not a protected veteran", ["I identify as a protected veteran", "I am not a protected veteran",
                                      "I don't wish to answer"], 1),
    ("Decline to self-identify", ["Male", "Female", "Decline To Self Identify"], 2),
    ("Bachelors", ["Bachelor's Degree", "Master's Degree", "PhD"], 0),
    ("Purple", ["Yes", "No"], None),
    ("", ["Yes", "No"], None),
])
def test_best_option(answer, options, expected):
    assert best_option(answer, options) == expected

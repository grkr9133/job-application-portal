import pytest


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """Every test gets its own empty data folder; autopilot never starts on its own."""
    d = tmp_path / "data"
    monkeypatch.setenv("JOBPILOT_DATA_DIR", str(d))
    monkeypatch.setenv("JOBPILOT_AUTOPILOT", "0")
    return d


@pytest.fixture
def conn(data_dir):
    from jobpilot import db

    c = db.connect()
    yield c
    c.close()


@pytest.fixture
def sample_profile():
    from jobpilot import profile

    p = profile.load()
    p.update(
        first_name="Jane", last_name="Doe", email="jane@example.com", phone="+1 555 0100",
        location="Austin, TX, United States", linkedin="https://www.linkedin.com/in/janedoe",
        github="https://github.com/janedoe", current_company="Initech", current_title="Software Engineer",
        resume_markdown="# Jane Doe\n\n## Experience\n- Built data pipelines in Python",
    )
    return p

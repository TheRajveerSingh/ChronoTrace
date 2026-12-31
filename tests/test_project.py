from datetime import datetime

import duckdb
import httpx
import pytest

from chronotrace import jira as jira_module
from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git
from chronotrace.jira import Jira
from chronotrace.load import load
from chronotrace.project import get_repo, load_project


def ticket(key, reporter="Ana Diaz", **fields):
    return {
        "key": key,
        "fields": {
            "summary": f"Summary of {key}",
            "description": None,
            "issuetype": {"name": "Bug"},
            "status": {"name": "Open"},
            "resolution": None,
            "created": "2026-01-02T10:00:00.000+0000",
            "resolutiondate": None,
            "assignee": None,
            "reporter": {"name": "adiaz", "displayName": reporter},
            "components": [{"name": "core"}],
            **fields,
        },
    }


def fake_jira(handler):
    return Jira("https://jira.example.com", transport=httpx.MockTransport(handler))


@pytest.fixture
def no_waiting(monkeypatch):
    monkeypatch.setattr(jira_module.time, "sleep", lambda seconds: None)


def test_all_pages_are_fetched():
    everything = [ticket(f"ABC-{n}") for n in range(250)]

    def handler(request):
        start = int(request.url.params["startAt"])
        return httpx.Response(200, json={"issues": everything[start : start + 100], "total": 250})

    with fake_jira(handler) as jira:
        assert len(jira.fetch_all("project = ABC")) == 250


def test_a_busy_jira_is_retried(no_waiting):
    answers = [httpx.Response(429), httpx.Response(200, json={"issues": [], "total": 0})]
    with fake_jira(lambda request: answers.pop(0)) as jira:
        assert jira.search("project = ABC", 5) == ([], 0)


def test_jira_errors_are_explained(no_waiting):
    def handler(request):
        return httpx.Response(400, json={"errorMessages": ["Field 'colour' does not exist."]})

    with fake_jira(handler) as jira, pytest.raises(ChronoTraceError, match="colour"):
        jira.search("colour = red", 5)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    run_git(path, "init", "--quiet", "--initial-branch=main")
    for day, old, new, message in [
        ("2026-01-05", None, "old/a.py", "ABC-1: Add a"),
        ("2026-01-06", "old/a.py", "new/a.py", "ABC-2: Move a"),
    ]:
        (path / new).parent.mkdir()
        if old:
            run_git(path, "mv", old, new)
        else:
            (path / new).write_text("one\ntwo\nthree\n")
        run_git(path, "add", "--all")
        identity = {"NAME": "Ana Diaz", "EMAIL": "ana@example.com", "DATE": f"{day}T12:00:00Z"}
        env = {f"GIT_AUTHOR_{key}": value for key, value in identity.items()}
        env |= {f"GIT_COMMITTER_{key}": value for key, value in identity.items()}
        run_git(path, "commit", "--quiet", "-m", message, env=env)
    return path


def test_renames_people_and_jira_links(repo, tmp_path):
    link = {"type": {"outward": "blocks"}, "outwardIssue": {"key": "ABC-2"}}
    issues = [ticket("ABC-1", issuelinks=[link]), ticket("ABC-2")]
    db = tmp_path / "test.duckdb"
    load(db, None, repo, issues=issues, since=datetime(2026, 1, 1))
    with duckdb.connect(str(db)) as con:
        # The Jira user and the Git author have the same name, so they are one person.
        assert con.execute("SELECT id, name FROM people").fetchall() == [
            ("ana@example.com", "Ana Diaz")
        ]
        renamed = con.execute("SELECT path, old_path FROM commit_files WHERE change = 'R'")
        assert renamed.fetchall() == [("new/a.py", "old/a.py")]
        linked = con.execute("SELECT source_id, target_id FROM refs WHERE method = 'jira_link'")
        assert linked.fetchall() == [("jira:ABC-1", "jira:ABC-2")]


def test_since_limits_the_history(repo, tmp_path):
    report = load(tmp_path / "test.duckdb", None, repo, issues=[], since=datetime(2026, 1, 6))
    assert report.counts == {"commit": 1}


def test_bad_options_are_explained(tmp_path):
    with pytest.raises(ChronoTraceError, match="No folder"):
        get_repo(str(tmp_path / "missing"))
    with pytest.raises(ChronoTraceError, match="https://"):
        get_repo("ext::sh://example.com")
    with pytest.raises(ChronoTraceError, match="both"):
        load_project(tmp_path / "x.duckdb", ".", datetime(2026, 1, 1), jira_url="https://x")
    with pytest.raises(ChronoTraceError, match="capitals"):
        load_project(tmp_path / "x.duckdb", ".", datetime(2026, 1, 1), "https://x", "A OR 1=1")

"""Untidy input that real projects contain."""

import os
import subprocess
import sys

import duckdb
import pytest

from chronotrace.code import analyse
from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git
from chronotrace.load import connect, load
from chronotrace.project import get_repo
from chronotrace.sample import SAMPLE_DIR, build_sample_repo

LINE = "[10:00] Ann: The caf\u00e9 order is fine"


@pytest.fixture
def repo(tmp_path):
    build_sample_repo(tmp_path / "repo")
    return tmp_path / "repo"


def commit(repo, message, name="Ann", email="ann@example.com"):
    identity = {
        f"GIT_{role}_{key}": value
        for role in ("AUTHOR", "COMMITTER")
        for key, value in (("NAME", name), ("EMAIL", email))
    }
    run_git(repo, "add", "--all")
    run_git(repo, "commit", "--allow-empty", "--quiet", "-m", message, env=identity)


def load_meeting(repo, tmp_path, date="2024-06-01", line=LINE, encoding="utf-8", title="Team sync"):
    folder = tmp_path / "meetings"
    folder.mkdir(exist_ok=True)
    text = f"# {title}\n\nDate: {date}\nAttendees: Ann\n\n{line}\n"
    (folder / "a.md").write_text(text, encoding=encoding)
    db = tmp_path / "test.duckdb"
    load(db, SAMPLE_DIR, repo, meetings=folder)
    with duckdb.connect(str(db)) as con:
        return con.execute(
            "SELECT title, transcript FROM meetings WHERE id = 'meeting:a'"
        ).fetchone()


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
def test_transcripts_from_any_editor_can_be_read(repo, tmp_path, encoding):
    title, transcript = load_meeting(repo, tmp_path, encoding=encoding)
    assert title == "Team sync"
    assert "caf\u00e9" in transcript


def test_transcripts_that_cannot_be_used_are_explained(repo, tmp_path):
    with pytest.raises(ChronoTraceError, match="2024-06-05"):
        load_meeting(repo, tmp_path, date="5 June")
    with pytest.raises(ChronoTraceError, match="no lines like"):
        load_meeting(repo, tmp_path, line="Ann 10:00\nThe order is fine")


def test_a_one_word_title_links_nothing(repo, tmp_path):
    sql = "SELECT count(*) FROM refs WHERE target_id = 'meeting:a'"
    for title, expected in (("tax", False), ("pricing review", True)):
        load_meeting(repo, tmp_path, title=title, date="2024-06-06", line="[00:00] Ann: Hi")
        with duckdb.connect(str(tmp_path / "test.duckdb")) as con:
            assert (con.execute(sql).fetchone()[0] > 0) == expected


def test_odd_commits_are_loaded(repo, tmp_path):
    commit(repo, "odd \x1f and \x1e characters", email="")
    assert load(tmp_path / "test.duckdb", SAMPLE_DIR, repo).counts["commit"] == 10


@pytest.mark.parametrize("terms", [400, 950, 5000])
def test_enormous_expressions_do_not_stop_a_load(repo, terms):
    (repo / "generated.py").write_text("x = " + " + ".join(["a"] * terms) + "\n")
    (repo / "user.py").write_text("from shop.tax import calculate_tax\n")
    commit(repo, "Add generated code")
    uses = analyse(repo)["code_uses"]
    assert any(row[0] == "user.py" for row in uses)


def test_reading_and_writing_at_once_is_explained(repo, tmp_path):
    db = tmp_path / "test.duckdb"
    load(db, SAMPLE_DIR, repo)
    with connect(db, read_only=True), pytest.raises(ChronoTraceError, match="retry"):
        connect(db)


def test_passwords_in_an_address_are_refused_and_not_repeated():
    with pytest.raises(ChronoTraceError) as error:
        get_repo("https://ann:secret@example.com/x.git")
    assert "secret" not in str(error.value)


def run(db, *args):
    env = os.environ | {"DUCKDB_PATH": str(db), "PYTHONIOENCODING": "cp1252"}
    command = [sys.executable, "-c", "from chronotrace.cli import app; app()", *args]
    return subprocess.run(command, env=env, capture_output=True, encoding="cp1252")


def test_emoji_can_be_saved_to_a_file(repo, tmp_path):
    load_meeting(repo, tmp_path, line="[10:00] Ann: Ship the caf\u00e9 page \U0001f680")
    result = run(tmp_path / "test.duckdb", "find", "ship the")
    assert result.returncode == 0, result.stderr
    assert "Ship the caf\u00e9 page ?" in result.stdout


def test_using_it_before_loading_is_explained(tmp_path):
    db = tmp_path / "test.duckdb"
    assert "chronotrace load" in run(db, "find", "tax").stdout  # no database yet
    duckdb.connect(str(db)).close()
    for command in ("find", "impact"):  # an empty one, as `doctor` creates
        result = run(db, command, "tax")
        assert result.returncode == 1
        assert "chronotrace load" in result.stdout

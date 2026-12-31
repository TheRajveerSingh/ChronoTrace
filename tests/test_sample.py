import json
import subprocess
import tomllib

import pytest

from chronotrace.config import ROOT
from chronotrace.sample import SAMPLE_DIR, SampleError, build_sample_repo


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    path = tmp_path_factory.mktemp("sample") / "repo"
    return path, build_sample_repo(path)


def git(path, *args):
    result = subprocess.run(
        ["git", *args], cwd=path, capture_output=True, encoding="utf-8", check=True
    )
    return result.stdout.strip()


def test_history_is_complete_and_repeatable(repo, tmp_path):
    path, hashes = repo
    assert git(path, "rev-list", "--reverse", "HEAD").split() == list(hashes.values())
    assert git(path, "status", "--porcelain") == ""
    assert build_sample_repo(tmp_path / "again") == hashes


def test_rebuild_replaces_only_its_own_output(repo, tmp_path):
    path, hashes = repo
    assert build_sample_repo(path) == hashes

    precious = tmp_path / "notes.txt"
    precious.write_text("keep me")
    with pytest.raises(SampleError):
        build_sample_repo(tmp_path)
    assert precious.read_text() == "keep me"


def test_every_expected_source_exists(repo):
    path, hashes = repo
    issues = json.loads((SAMPLE_DIR / "jira/issues.json").read_text(encoding="utf-8"))["issues"]
    known = {f"commit:{commit}" for commit in hashes}
    known |= {f"jira:{issue['key']}" for issue in issues}
    known |= {f"meeting:{file.stem}" for file in (SAMPLE_DIR / "meetings").glob("*.md")}
    known |= {f"adr:{file.name[:7]}" for file in (path / "docs/adr").glob("*.md")}
    for file in (SAMPLE_DIR / "slack").glob("*/*.json"):
        for message in json.loads(file.read_text(encoding="utf-8")):
            known.add(f"slack:{file.parent.name}/{message['ts']}")

    questions = tomllib.loads((ROOT / "eval/questions.toml").read_text(encoding="utf-8"))
    for question in questions["question"]:
        assert question["sources"], question["id"]
        assert set(question["sources"]) <= known, question["id"]

"""Build the Git repositories of the sample shop and the demo project from files.

Git cannot store one repository inside another, so the history is kept as a manifest
plus one folder of changed files per commit. Names and dates are fixed, which gives
every machine the same commit hashes.
"""

import json
import os
import shutil
import stat
from pathlib import Path

from chronotrace.config import ROOT
from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git

SAMPLE_DIR = ROOT / "sample_data"
SAMPLE_REPO = ROOT / "data" / "sample_repo"
DEMO_DIR = ROOT / "Demo Project" / "RideLine"
DEMO_REPO = ROOT / "data" / "demo_repo"
MARKER = "chronotrace-sample"


class SampleError(ChronoTraceError):
    """The sample repository could not be built."""


def _remove_old(target: Path) -> None:
    if not target.exists():
        return
    if not (target / ".git" / MARKER).exists():
        raise SampleError(f"{target} exists but was not created by this command; not touching it.")

    def make_writable(func, path, _exc):  # Git marks its objects read-only on Windows.
        os.chmod(path, stat.S_IWRITE)
        func(path)

    try:
        shutil.rmtree(target, onexc=make_writable)
    except OSError as exc:
        raise SampleError(f"Cannot replace {target}. Close programs using it and retry.") from exc


def build_repo(source: Path, target: Path) -> dict[str, str]:
    """Recreate a repository and return {manifest commit id: Git hash}."""
    commits = json.loads((source / "commits.json").read_text(encoding="utf-8"))

    _remove_old(target)
    target.mkdir(parents=True)
    run_git(target, "init", "--quiet", "--initial-branch=main")
    (target / ".git" / MARKER).touch()

    hashes = {}
    for commit in commits:
        folder = source / commit["id"]
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                destination = target / file.relative_to(folder)
                destination.parent.mkdir(parents=True, exist_ok=True)
                text = file.read_text(encoding="utf-8")
                destination.write_text(text, encoding="utf-8", newline="\n")
        run_git(target, "add", "--all")
        identity = {}
        for role in ("AUTHOR", "COMMITTER"):
            identity[f"GIT_{role}_NAME"] = commit["author"]
            identity[f"GIT_{role}_EMAIL"] = commit["email"]
            identity[f"GIT_{role}_DATE"] = commit["date"]
        run_git(target, "commit", "--quiet", "-m", commit["message"], env=identity)
        hashes[commit["id"]] = run_git(target, "rev-parse", "HEAD")
    return hashes


def build_sample_repo(target: Path = SAMPLE_REPO) -> dict[str, str]:
    return build_repo(SAMPLE_DIR / "repo", target)


def build_demo_repo(target: Path = DEMO_REPO) -> dict[str, str]:
    return build_repo(DEMO_DIR / "history", target)

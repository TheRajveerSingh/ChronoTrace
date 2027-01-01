"""Run Git commands."""

import os
import subprocess
from pathlib import Path

from chronotrace.errors import ChronoTraceError


def _clean_env() -> dict[str, str]:
    # Ignore the user's own Git settings (signing, line endings, output format).
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # Fail instead of waiting for a password that nobody can see being asked for.
    return clean | {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "SSH_ASKPASS": "",
    }


def run_git(
    repo: Path, *args: str, env: dict[str, str] | None = None, allow_exit_1: bool = False
) -> str:
    if not Path(repo).is_dir():
        raise ChronoTraceError(
            f"The repository {repo} is gone. Run `uv run chronotrace load` again."
        )
    options = ["core.autocrlf=false", "core.fileMode=false", "core.quotePath=false"]
    command = ["git", *(part for option in options for part in ("-c", option)), *args]
    try:
        result = subprocess.run(
            command,
            cwd=repo,
            env=_clean_env() | (env or {}),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except FileNotFoundError as exc:
        raise ChronoTraceError("Git is not installed or not on PATH.") from exc
    except subprocess.CalledProcessError as exc:
        if allow_exit_1 and exc.returncode == 1:  # how `git grep` says it found nothing
            return ""
        raise ChronoTraceError(f"git {args[0]} failed: {exc.stderr.strip()}") from exc
    return result.stdout.strip("\r\n")


def read_files(repo: Path, suffix: str) -> dict[str, bytes]:
    """The content of every file with this ending in the latest commit."""
    listing = run_git(repo, "ls-tree", "-r", "-z", "HEAD")
    wanted = {}
    for entry in listing.split("\0"):
        details, _, path = entry.partition("\t")
        # Mode 120000 is a symbolic link; its content is only a path.
        if path.endswith(suffix) and details.startswith("100"):
            wanted[path] = details.split()[2]
    if not wanted:
        return {}
    result = subprocess.run(
        ["git", "cat-file", "--batch"],
        cwd=repo,
        env=_clean_env(),
        input="\n".join(wanted.values()).encode() + b"\n",
        capture_output=True,
        check=True,
    )
    files, output, position = {}, result.stdout, 0
    for path in wanted:
        end = output.index(b"\n", position)
        size = int(output[position:end].split()[2])
        files[path] = output[end + 1 : end + 1 + size]
        position = end + 1 + size + 1
    return files

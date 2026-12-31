"""Run Git commands."""

import os
import subprocess
from pathlib import Path

from chronotrace.errors import ChronoTraceError


def run_git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    # Ignore the user's own Git settings (signing, line endings, output format).
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    clean |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    options = ["core.autocrlf=false", "core.fileMode=false", "core.quotePath=false"]
    command = ["git", *(part for option in options for part in ("-c", option)), *args]
    try:
        result = subprocess.run(
            command,
            cwd=repo,
            env=clean | (env or {}),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except FileNotFoundError as exc:
        raise ChronoTraceError("Git is not installed or not on PATH.") from exc
    except subprocess.CalledProcessError as exc:
        raise ChronoTraceError(f"git {args[0]} failed: {exc.stderr.strip()}") from exc
    # Not strip(): Python counts Git's \x1e and \x1f separators as whitespace.
    return result.stdout.strip("\r\n")

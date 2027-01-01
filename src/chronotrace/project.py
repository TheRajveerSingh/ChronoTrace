"""Load a real project: a Git repository and, if given, its Jira project."""

import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from chronotrace.config import ROOT
from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git
from chronotrace.jira import Jira
from chronotrace.load import LoadReport, load
from chronotrace.slack import SlackData

REPOS = ROOT / "data" / "repos"


def get_repo(repo: str) -> Path:
    """Return a local repository. A URL is cloned once, then updated on later runs."""
    if "://" not in repo:
        path = Path(repo).resolve()
        if not path.is_dir():
            raise ChronoTraceError(f"No folder at {path}. Give a folder or an https:// address.")
        run_git(path, "rev-parse", "--git-dir")
        return path
    if not repo.startswith("https://"):
        raise ChronoTraceError("Use an https:// address for the repository.")
    if "@" in repo.removeprefix("https://").split("/")[0]:
        # It would end up in a folder name and in error messages.
        raise ChronoTraceError(
            "Leave the username and password out of the address. For a private repository, "
            "clone it yourself and give the folder."
        )

    name = re.sub(r"[^\w.-]+", "_", repo.removeprefix("https://").removesuffix(".git"))
    target = REPOS / f"{name}.git"
    if target.exists():
        run_git(target, "fetch", "--quiet", "origin", "+HEAD:refs/heads/chronotrace")
    else:
        # Clone under a temporary name, so an interrupted clone is not mistaken for a good one.
        REPOS.mkdir(parents=True, exist_ok=True)
        partial = REPOS / f"{name}.partial-{datetime.now():%Y%m%d%H%M%S}"
        try:
            run_git(
                REPOS, "clone", "--quiet", "--bare", "--single-branch", "--", repo, str(partial)
            )
        except ChronoTraceError as exc:
            raise ChronoTraceError(
                f"Cannot download {repo}. Check the address. If it is private, clone it yourself "
                f"and give the folder. ({str(exc).splitlines()[-1]})"
            ) from exc
        run_git(partial, "fetch", "--quiet", "origin", "+HEAD:refs/heads/chronotrace")
        partial.rename(target)
    run_git(target, "symbolic-ref", "HEAD", "refs/heads/chronotrace")
    return target


def load_project(
    db_path: Path,
    repo: str,
    since: datetime,
    jira_url: str | None = None,
    project: str | None = None,
    slack: SlackData | None = None,
    meetings: Path | None = None,
    progress: Callable[[str], None] = lambda message: None,
) -> LoadReport:
    if bool(jira_url) != bool(project):
        raise ChronoTraceError("Give both --jira and --project, or neither.")
    if project and not re.fullmatch(r"[A-Z][A-Z0-9_]+", project):
        raise ChronoTraceError("--project is the ticket prefix in capitals, such as KAFKA.")

    progress("Getting the Git repository (the first time can take several minutes)...")
    path = get_repo(repo)

    issues = []
    if jira_url and project:
        with Jira(jira_url) as jira:
            progress(f"Fetching {project} tickets changed since {since:%Y-%m-%d}...")
            issues = jira.fetch_all(f'project = {project} AND updated >= "{since:%Y-%m-%d}"')
            log = run_git(path, "log", f"--since={since.isoformat()}", "--format=%B")
            named = set(re.findall(rf"\b{project}-\d+\b", log))
            older = named - {issue["key"] for issue in issues}
            progress(f"Fetching {len(older)} older tickets named in commits...")
            issues += jira.fetch_keys(older)
            # One step further, so that the reasons those tickets point to are there too.
            text = "\n".join(
                str(i["fields"][f]) for i in issues for f in ("summary", "description")
            )
            mentioned = set(re.findall(rf"\b{project}-\d+\b", text))
            mentioned |= {
                other["key"]
                for issue in issues
                for link in issue["fields"].get("issuelinks", [])
                if (other := link.get("outwardIssue") or link.get("inwardIssue"))
                and other["key"].startswith(f"{project}-")
            }
            mentioned -= {issue["key"] for issue in issues}
            progress(f"Fetching {len(mentioned)} tickets that those tickets refer to...")
            issues += jira.fetch_keys(mentioned)

    progress("Loading into DuckDB...")
    return load(db_path, None, path, issues, since, jira_url, slack, meetings)

"""Load Slack, Jira, meetings, ADRs and commits into DuckDB.

Every load rebuilds the tables from the source files in one transaction, so running it
twice gives the same result and a failed load leaves the previous data in place.
All times are stored in UTC.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git
from chronotrace.noise import noise_reason

SCHEMA = """
CREATE OR REPLACE TABLE people (email TEXT PRIMARY KEY, name TEXT, role TEXT);
CREATE OR REPLACE TABLE jira_tickets (
    id TEXT PRIMARY KEY, key TEXT, title TEXT, description TEXT, type TEXT, status TEXT,
    resolution TEXT, created_at TIMESTAMP, resolved_at TIMESTAMP, assignee TEXT, reporter TEXT,
    labels TEXT[]
);
CREATE OR REPLACE TABLE slack_messages (
    id TEXT PRIMARY KEY, channel TEXT, author TEXT, text TEXT, sent_at TIMESTAMP,
    thread_id TEXT, is_noise BOOLEAN, noise_reason TEXT
);
CREATE OR REPLACE TABLE commits (
    id TEXT PRIMARY KEY, hash TEXT, author TEXT, message TEXT, committed_at TIMESTAMP
);
CREATE OR REPLACE TABLE commit_files (
    commit_id TEXT, path TEXT, change TEXT, old_path TEXT
);
CREATE OR REPLACE TABLE adrs (
    id TEXT PRIMARY KEY, key TEXT, title TEXT, status TEXT, decided_at TIMESTAMP, path TEXT,
    body TEXT
);
CREATE OR REPLACE TABLE meetings (
    id TEXT PRIMARY KEY, title TEXT, held_at TIMESTAMP, attendees TEXT[], transcript TEXT
);
CREATE OR REPLACE TABLE meeting_points (
    meeting_id TEXT, line INTEGER, speaker TEXT, kind TEXT, text TEXT
);
CREATE OR REPLACE TABLE refs (
    source_id TEXT, target_id TEXT, method TEXT, confidence DOUBLE, target_exists BOOLEAN
);
CREATE OR REPLACE VIEW all_sources AS
    SELECT id, 'jira' AS source, key || ': ' || title AS title,
           title || chr(10) || coalesce(description, '') AS content,
           coalesce(p.name, reporter) AS author, created_at AS happened_at, false AS is_noise
    FROM jira_tickets LEFT JOIN people p ON p.email = reporter
    UNION ALL
    SELECT id, 'slack', '#' || channel, text, coalesce(p.name, author), sent_at, is_noise
    FROM slack_messages LEFT JOIN people p ON p.email = author
    UNION ALL
    SELECT id, 'commit', split_part(message, chr(10), 1),
           message || chr(10) || coalesce((
               SELECT string_agg(path, chr(10) ORDER BY path)
               FROM commit_files WHERE commit_id = commits.id
           ), ''),
           coalesce(p.name, author), committed_at, false
    FROM commits LEFT JOIN people p ON p.email = author
    UNION ALL
    SELECT id, 'adr', key || ': ' || title, body, NULL, decided_at, false FROM adrs
    UNION ALL
    SELECT id, 'meeting', title, transcript, NULL, held_at, false FROM meetings;
"""


@dataclass(frozen=True)
class LoadReport:
    counts: dict[str, int]
    noise: int
    duplicates: int
    missing: list[tuple[str, str]]


def _utc(text: str | None) -> datetime | None:
    if not text:
        return None
    moment = datetime.fromisoformat(text)
    return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ChronoTraceError(f"Missing file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ChronoTraceError(f"{path} is not valid JSON (line {exc.lineno}).") from exc


def _insert(con, table: str, rows: list[tuple]) -> None:
    if rows:
        marks = ", ".join("?" * len(rows[0]))
        con.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)


def _load_jira(con, folder: Path) -> None:
    rows = {}
    for issue in _json(folder / "issues.json")["issues"]:
        f = issue["fields"]
        rows[issue["key"]] = (
            f"jira:{issue['key']}",
            issue["key"],
            f["summary"],
            f["description"],
            f["issuetype"]["name"],
            f["status"]["name"],
            (f["resolution"] or {}).get("name"),
            _utc(f["created"]),
            _utc(f["resolutiondate"]),
            (f["assignee"] or {}).get("emailAddress"),
            (f["reporter"] or {}).get("emailAddress"),
            f["labels"],
        )
    _insert(con, "jira_tickets", list(rows.values()))


def _load_slack(con, folder: Path) -> int:
    """Load messages and people; return how many duplicates were skipped."""
    users = {user["id"]: user["profile"] for user in _json(folder / "users.json")}
    _insert(con, "people", [(u["email"], u["real_name"], u["title"]) for u in users.values()])
    first_names = {u["real_name"].split()[0].lower() for u in users.values()}

    messages, duplicates = {}, 0
    for file in sorted(folder.glob("*/*.json")):
        channel = file.parent.name
        for message in _json(file):
            message_id = f"slack:{channel}/{message['ts']}"
            if message_id in messages:
                duplicates += 1
                continue
            reason = noise_reason(message["text"], "bot_id" in message, first_names)
            thread = f"slack:{channel}/{message.get('thread_ts', message['ts'])}"
            messages[message_id] = (channel, message, thread, reason)

    # "ok" can matter as a reply, so a thread is noise only if all of it is.
    useful_threads = {thread for _, _, thread, reason in messages.values() if not reason}
    rows = []
    for message_id, (channel, message, thread, reason) in messages.items():
        if thread in useful_threads:
            reason = None
        author = users.get(message.get("user"), {}).get("email")
        sent_at = datetime.fromtimestamp(float(message["ts"]), UTC).replace(tzinfo=None)
        rows.append(
            (message_id, channel, author, message["text"], sent_at, thread, bool(reason), reason)
        )
    _insert(con, "slack_messages", rows)
    return duplicates


def _load_commits(con, repo: Path) -> None:
    log = run_git(repo, "log", "--name-status", "--format=%x1e%H%x1f%ae%x1f%aI%x1f%B%x1f")
    commits, files = [], []
    for record in log.split("\x1e")[1:]:
        commit_hash, email, date, message, changes = record.split("\x1f")
        commit_id = f"commit:{commit_hash}"
        commits.append((commit_id, commit_hash, email, message.strip(), _utc(date)))
        for line in changes.strip().splitlines():
            change, *paths = line.split("\t")
            old_path = paths[0] if len(paths) == 2 else None  # renames list both paths
            files.append((commit_id, paths[-1], change[0], old_path))
    _insert(con, "commits", commits)
    _insert(con, "commit_files", files)


def _field(name: str, text: str, file: Path) -> str:
    match = re.search(rf"^(?:- )?{name}:[ \t]*(.+)$", text, re.MULTILINE)
    if not match:
        raise ChronoTraceError(f"{file} has no '{name}:' line.")
    return match[1].strip()


def _load_adrs(con, repo: Path) -> None:
    rows = []
    for file in sorted((repo / "docs" / "adr").glob("*.md")):
        text = file.read_text(encoding="utf-8")
        heading = re.match(r"# (ADR-\d+): (.+)", text)
        if not heading:
            raise ChronoTraceError(f"{file} must start with '# ADR-<number>: <title>'.")
        key, title = heading.groups()
        status, date = _field("Status", text, file), _utc(_field("Date", text, file))
        path = file.relative_to(repo).as_posix()
        rows.append((f"adr:{key}", key, title.strip(), status, date, path, text))
    _insert(con, "adrs", rows)


def _load_meetings(con, folder: Path) -> None:
    meetings, points = [], []
    for file in sorted(folder.glob("*.md")):
        text = file.read_text(encoding="utf-8")
        meeting_id = f"meeting:{file.stem}"
        title = text.splitlines()[0].removeprefix("# ") if text else file.stem
        attendees = [name.strip() for name in _field("Attendees", text, file).split(",")]
        day, start = _field("Date", text, file), None
        for number, line in enumerate(text.splitlines(), 1):
            spoken = re.match(r"\[(\d\d:\d\d)\] ([^:]+): (.+)", line)
            if not spoken:
                continue
            start = start or spoken[1]
            marked = re.match(r"(Decision|Action): (.+)", spoken[3])
            if marked:
                kind = marked[1].lower()
                points.append((meeting_id, number, spoken[2], kind, marked[2]))
        held_at = _utc(f"{day}T{start or '00:00'}")
        meetings.append((meeting_id, title, held_at, attendees, text))
    _insert(con, "meetings", meetings)
    _insert(con, "meeting_points", points)


def _find_refs(con) -> None:
    """Record every ticket or ADR that a source names, even if it does not exist."""
    items = con.execute("SELECT id, content FROM all_sources").fetchall()
    known = {item_id for item_id, _ in items}
    # Only look for project keys we have, so "UTF-8" is not mistaken for a ticket.
    projects = {item_id[5:].rsplit("-", 1)[0] for item_id in known if item_id.startswith("jira:")}
    patterns = [("adr", re.compile(r"\bADR-\d+\b"))]
    if projects:
        names = "|".join(sorted(map(re.escape, projects)))
        patterns.append(("jira", re.compile(rf"\b(?:{names})-\d+\b")))

    rows = []
    for item_id, content in items:
        for kind, pattern in patterns:
            for key in sorted(set(pattern.findall(content))):
                target = f"{kind}:{key}"
                if target != item_id:
                    rows.append((item_id, target, "explicit_id", 1.0, target in known))
    _insert(con, "refs", rows)


def connect(db_path: Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    if read_only and not db_path.exists():
        raise ChronoTraceError("Nothing is loaded yet. Run `chronotrace load` first.")
    try:
        return duckdb.connect(str(db_path), read_only=read_only)
    except duckdb.IOException as exc:
        raise ChronoTraceError(
            f"Cannot open {db_path}. Close any other program using it and retry."
        ) from exc


def load(db_path: Path, data_dir: Path, repo: Path) -> LoadReport:
    if not (repo / ".git").exists():
        raise ChronoTraceError(f"No Git repository at {repo}. Run `chronotrace sample` first.")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as con:
        con.begin()
        try:
            con.execute(SCHEMA)
            _load_jira(con, data_dir / "jira")
            duplicates = _load_slack(con, data_dir / "slack")
            _load_commits(con, repo)
            _load_adrs(con, repo)
            _load_meetings(con, data_dir / "meetings")
            _find_refs(con)
        except Exception:
            con.rollback()
            raise
        con.commit()
        counts = con.execute(
            "SELECT source, count(*) FROM all_sources GROUP BY source ORDER BY source"
        ).fetchall()
        noise = con.execute("SELECT count(*) FROM slack_messages WHERE is_noise").fetchone()[0]
        missing = con.execute(
            "SELECT source_id, target_id FROM refs WHERE NOT target_exists ORDER BY ALL"
        ).fetchall()
    return LoadReport(dict(counts), noise, duplicates, missing)


def find(
    db_path: Path, text: str, since: datetime | None = None, until: datetime | None = None
) -> list[tuple]:
    """Search all sources, oldest first. Noise is left out; `until` includes that whole day."""
    with connect(db_path, read_only=True) as con:
        try:
            return con.execute(
                """
                SELECT happened_at, source, title, author, content, id FROM all_sources
                WHERE NOT is_noise
                  AND contains(lower(title || ' ' || content), lower($text))
                  AND ($since::TIMESTAMP IS NULL OR happened_at >= $since::TIMESTAMP)
                  AND ($until::TIMESTAMP IS NULL
                       OR happened_at < $until::TIMESTAMP + INTERVAL 1 DAY)
                ORDER BY happened_at, id
                """,
                {"text": text, "since": since, "until": until},
            ).fetchall()
        except duckdb.CatalogException as exc:
            raise ChronoTraceError("Nothing is loaded yet. Run `chronotrace load` first.") from exc

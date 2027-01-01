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

from chronotrace.code import SCHEMA as CODE_SCHEMA
from chronotrace.code import analyse
from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git
from chronotrace.links import find_links
from chronotrace.noise import noise_reason
from chronotrace.notes import SPOKEN, restore
from chronotrace.slack import SlackData, display_name

SCHEMA = """
CREATE OR REPLACE TABLE people (id TEXT PRIMARY KEY, name TEXT, role TEXT);
CREATE OR REPLACE TABLE project (
    loaded_since TIMESTAMP, jira_url TEXT, repo TEXT, commit TEXT
);
CREATE OR REPLACE TABLE jira_tickets (
    id TEXT PRIMARY KEY, key TEXT, title TEXT, description TEXT, type TEXT, status TEXT,
    resolution TEXT, created_at TIMESTAMP, resolved_at TIMESTAMP, assignee TEXT, reporter TEXT,
    features TEXT[]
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
    meeting_id TEXT, line INTEGER, speaker TEXT, kind TEXT, text TEXT,
    quote TEXT,  -- set when the point was noted by a reader, not marked in the transcript
    about TEXT[]  -- the tickets and ADRs the reader linked it to
);
CREATE OR REPLACE TABLE refs (
    source_id TEXT, target_id TEXT, method TEXT, confidence DOUBLE, evidence TEXT,
    target_exists BOOLEAN
);
CREATE OR REPLACE VIEW all_sources AS
    SELECT jira_tickets.id, 'jira' AS source, key || ': ' || title AS title,
           title || chr(10) || coalesce(description, '') AS content,
           coalesce(p.name, reporter) AS author, created_at AS happened_at, false AS is_noise
    FROM jira_tickets LEFT JOIN people p ON p.id = reporter
    UNION ALL
    SELECT slack_messages.id, 'slack', '#' || channel, text,
           coalesce(p.name, author), sent_at, is_noise
    FROM slack_messages LEFT JOIN people p ON p.id = author
    UNION ALL
    SELECT commits.id, 'commit', split_part(message, chr(10), 1),
           message || chr(10) || coalesce((
               SELECT string_agg(path, chr(10) ORDER BY path)
               FROM commit_files WHERE commit_id = commits.id
           ), ''),
           coalesce(p.name, author), committed_at, false
    FROM commits LEFT JOIN people p ON p.id = author
    UNION ALL
    SELECT id, 'adr', key || ': ' || title, body, NULL, decided_at, false FROM adrs
    UNION ALL
    SELECT id, 'meeting', title,
           transcript || coalesce((
               SELECT chr(10) || string_agg(text, chr(10) ORDER BY line)
               FROM meeting_points WHERE meeting_id = meetings.id AND quote IS NOT NULL
           ), ''),
           NULL, held_at, false
    FROM meetings;
"""


@dataclass(frozen=True)
class LoadReport:
    counts: dict[str, int]
    noise: int
    duplicates: int
    missing: list[tuple[str, str]]
    python_files: int = 0
    changed_meetings: int = 0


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


class People:
    """Everyone seen so far. The same email, or failing that the same name, is one person."""

    def __init__(self) -> None:
        self.rows: dict[str, tuple[str, str, str | None]] = {}
        self._by_name: dict[str, str] = {}

    def add(self, person_id: str, name: str, role: str | None = None) -> str:
        known = person_id if person_id in self.rows else self._by_name.get(name.lower())
        if known:
            return known
        self.rows[person_id] = (person_id, name, role)
        self._by_name[name.lower()] = person_id
        return person_id

    def add_jira(self, user: dict | None) -> str | None:
        if not user:
            return None
        # Public Jira sites hide email addresses.
        person_id = user.get("emailAddress") or f"jira:{user.get('name') or user['displayName']}"
        return self.add(person_id, user["displayName"])


def _load_jira(con, issues: list[dict], people: People) -> None:
    rows, links = {}, set()
    for issue in issues:
        f, ticket_id = issue["fields"], f"jira:{issue['key']}"
        # Components say which part of the product a ticket is about; labels are a fallback.
        parts = f["components"] if "components" in f else None
        features = [c["name"] for c in parts] if parts is not None else f.get("labels", [])
        rows[ticket_id] = (
            ticket_id,
            issue["key"],
            f["summary"],
            f["description"],
            f["issuetype"]["name"],
            f["status"]["name"],
            (f["resolution"] or {}).get("name"),
            _utc(f["created"]),
            _utc(f["resolutiondate"]),
            people.add_jira(f["assignee"]),
            people.add_jira(f["reporter"]),
            features,
        )
        if parent := f.get("parent"):
            links.add((ticket_id, f"jira:{parent['key']}", "part of"))
        for link in f.get("issuelinks", []):
            # Jira lists each link on both tickets, so keep only one direction.
            if other := link.get("outwardIssue"):
                links.add((ticket_id, f"jira:{other['key']}", link["type"]["outward"]))
    _insert(con, "jira_tickets", list(rows.values()))
    known = [(a, b, "jira_link", 1.0, why, True) for a, b, why in links if a in rows and b in rows]
    _insert(con, "refs", sorted(known))


def _read_slack(folder: Path) -> SlackData:
    """Read a Slack export."""
    channels: dict[str, list[dict]] = {}
    for file in sorted(folder.glob("*/*.json")):
        channels.setdefault(file.parent.name, []).extend(_json(file))
    return SlackData(_json(folder / "users.json"), channels)


def _load_slack(con, sources: list[SlackData], people: People) -> int:
    """Load messages and the people who wrote them; return how many duplicates were skipped."""
    written = [(name, m) for data in sources for name, ms in data.channels.items() for m in ms]
    writers = {message.get("user") for _, message in written}
    authors, first_names = {}, set()
    for user in (user for data in sources for user in data.users):
        name, profile = display_name(user), user["profile"]
        first_names.add(name.split()[0].lower())
        if user["id"] in writers:
            # Slack hides the email address of some people.
            person_id = profile.get("email") or f"slack:{user['id']}"
            authors[user["id"]] = people.add(person_id, name, profile.get("title") or None)

    messages, duplicates = {}, 0
    for channel, message in written:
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
        author = authors.get(message.get("user"))
        sent_at = datetime.fromtimestamp(float(message["ts"]), UTC).replace(tzinfo=None)
        rows.append(
            (message_id, channel, author, message["text"], sent_at, thread, bool(reason), reason)
        )
    _insert(con, "slack_messages", rows)
    return duplicates


def _load_commits(con, repo: Path, people: People, since: datetime | None) -> None:
    window = [f"--since={since.isoformat()}"] if since else []
    log = run_git(
        repo, "log", *window, "--find-renames", "--name-status",
        # A NUL is the one character that no name or message can contain.
        "--format=%x00%H%x00%aE%x00%aN%x00%cI%x00%B%x00",
    )  # fmt: skip
    commits, files = [], []
    fields = log.split("\0")[1:]
    for record in zip(*[iter(fields)] * 6, strict=True):
        commit_hash, email, name, date, message, changes = record
        commit_id = f"commit:{commit_hash}"
        author = people.add(email or f"git:{name}", name)
        commits.append((commit_id, commit_hash, author, message.strip(), _utc(date)))
        for line in changes.strip().splitlines():
            change, *paths = line.split("\t")
            old_path = paths[0] if len(paths) == 2 else None  # renames list both paths
            files.append((commit_id, paths[-1], change[0], old_path))
            if change[0] == "R":
                files.append((commit_id, old_path, "D", None))
    _insert(con, "commits", commits)
    _insert(con, "commit_files", files)


def _text(file: Path) -> str:
    """Read a text file, however the editor saved it."""
    content = file.read_bytes()
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def _date(text: str, file: Path) -> datetime:
    try:
        return _utc(text)
    except ValueError as exc:
        raise ChronoTraceError(f"{file} has the date '{text}'. Write it like 2024-06-05.") from exc


def _field(name: str, text: str, file: Path) -> str:
    match = re.search(rf"^(?:- )?{name}:[ \t]*(.+)$", text, re.MULTILINE)
    if not match:
        raise ChronoTraceError(f"{file} has no '{name}:' line.")
    return match[1].strip()


def _load_adrs(con, repo: Path) -> None:
    rows = []
    paths = run_git(repo, "ls-tree", "-r", "--name-only", "HEAD", "--", "docs/adr/").splitlines()
    for path in sorted(p for p in paths if re.search(r"/ADR-\d+[^/]*\.md$", p)):
        text, file = run_git(repo, "show", f"HEAD:{path}"), Path(path)
        heading = re.match(r"# (ADR-\d+): (.+)", text)
        if not heading:
            raise ChronoTraceError(f"{file} must start with '# ADR-<number>: <title>'.")
        key, title = heading.groups()
        status, date = _field("Status", text, file), _date(_field("Date", text, file), file)
        rows.append((f"adr:{key}", key, title.strip(), status, date, path, text))
    _insert(con, "adrs", rows)


def _load_meetings(con, folders: list[Path]) -> None:
    meetings, points = [], []
    files = {}
    for folder in folders:
        found = {file.stem: file for file in sorted(folder.glob("*.md"))}
        if not found:
            raise ChronoTraceError(f"No .md files in {folder}.")
        files |= found
    for file in files.values():
        text = _text(file)
        meeting_id = f"meeting:{file.stem}"
        title = text.splitlines()[0].removeprefix("# ") if text else file.stem
        attendees = [name.strip() for name in _field("Attendees", text, file).split(",")]
        day, start = _field("Date", text, file), None
        for number, line in enumerate(text.splitlines(), 1):
            spoken = SPOKEN.match(line)
            if not spoken:
                continue
            start = start or spoken[1]
            marked = re.match(r"(Decision|Action): (.+)", spoken[3])
            if marked:
                kind = marked[1].lower()
                points.append((meeting_id, number, spoken[2], kind, marked[2], None, None))
        if not start:
            raise ChronoTraceError(f"{file} has no lines like '[14:06] Marcus Lee: Sounds good.'")
        _date(day, file)
        held_at = _date(f"{day}T{start}", file)
        meetings.append((meeting_id, title, held_at, attendees, text))
    _insert(con, "meetings", meetings)
    _insert(con, "meeting_points", points)


def connect(db_path: Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    if read_only and not db_path.exists():
        raise ChronoTraceError("Nothing is loaded yet. Run `uv run chronotrace load` first.")
    try:
        return duckdb.connect(str(db_path), read_only=read_only)
    except (duckdb.IOException, duckdb.ConnectionException) as exc:
        raise ChronoTraceError(
            f"Cannot open {db_path}. Close any other program using it and retry."
        ) from exc


def load(
    db_path: Path,
    data_dir: Path | None,
    repo: Path,
    issues: list[dict] | None = None,
    since: datetime | None = None,
    jira_url: str | None = None,
    slack: SlackData | None = None,
    meetings: Path | None = None,
) -> LoadReport:
    """Load a repository, plus Slack, meetings and (unless given) tickets from data_dir.

    Messages in `slack`, and files in the `meetings` folder, are added to those in data_dir.
    """
    if not repo.exists():
        raise ChronoTraceError(
            f"No Git repository at {repo}. Run `uv run chronotrace sample` first."
        )
    if issues is None:
        issues = _json(data_dir / "jira" / "issues.json")["issues"] if data_dir else []
    people, duplicates = People(), 0
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as con:
        con.begin()
        try:
            con.execute(SCHEMA)
            commit = run_git(repo, "rev-parse", "HEAD")
            con.execute(
                "INSERT INTO project VALUES (?, ?, ?, ?)", [since, jira_url, str(repo), commit]
            )
            con.execute(CODE_SCHEMA)
            for table, rows in analyse(repo).items():
                _insert(con, table, rows)
            sources = [_read_slack(data_dir / "slack")] if data_dir else []
            sources += [slack] if slack else []
            duplicates = _load_slack(con, sources, people)
            folders = [data_dir / "meetings"] if data_dir else []
            _load_meetings(con, folders + ([meetings] if meetings else []))
            _load_commits(con, repo, people, since)
            _load_jira(con, issues, people)
            _load_adrs(con, repo)
            _insert(con, "people", list(people.rows.values()))
            find_links(con)
            changed_meetings = restore(con)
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
        python_files = con.execute("SELECT count(*) FROM code_files").fetchone()[0]
    return LoadReport(dict(counts), noise, duplicates, missing, python_files, changed_meetings)


def matching_lines(content: str, title: str, text: str) -> list[str]:
    """Up to three lines that contain the text and are not already in the title.

    When only the title or author matched, the first line is returned instead.
    """
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    matches = [line for line in lines if text.lower() in line.lower()]
    return [line for line in (matches or lines[:1]) if line not in title][:3]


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
                  AND contains(
                      lower(concat_ws(' ', title, author, content)), lower($text)
                  )
                  AND ($since::TIMESTAMP IS NULL OR happened_at >= $since::TIMESTAMP)
                  AND ($until::TIMESTAMP IS NULL
                       OR happened_at < $until::TIMESTAMP + INTERVAL 1 DAY)
                ORDER BY happened_at, id
                """,
                {"text": text, "since": since, "until": until},
            ).fetchall()
        except duckdb.CatalogException as exc:
            raise ChronoTraceError(
                "Nothing is loaded yet. Run `uv run chronotrace load` first."
            ) from exc

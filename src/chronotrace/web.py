"""The timeline page: a small read-only web server for this computer only."""

import json
import sys
from collections.abc import Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import duckdb
from neo4j import Driver
from neo4j.exceptions import DriverError, Neo4jError

from chronotrace.config import Settings
from chronotrace.errors import ChronoTraceError
from chronotrace.graph import links_between, open_graph
from chronotrace.impact import Use, impact
from chronotrace.load import connect
from chronotrace.why import Event, most_relevant, why

HOST = "127.0.0.1"
PAGE = Path(__file__).parent / "page"
FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
FIRST_EVENTS = 40
MAX_EVENTS = 300
TEXT_LIMIT = 20_000

# Everything that can be opened, best match first. Every word typed must appear.
SEARCH = """
WITH items AS (
    SELECT 'file' AS source, path AS id, path AS title, '' AS content, NULL AS happened_at,
           parse_filename(path) AS key,
           arg_max(change, committed_at) = 'D' AS deleted
    FROM commit_files JOIN commits ON commits.id = commit_id GROUP BY path
    UNION ALL
    SELECT 'file', path, path, '', NULL, parse_filename(path), false
    FROM code_files WHERE path NOT IN (SELECT path FROM commit_files)
    UNION ALL
    SELECT DISTINCT 'feature', label, label, '', NULL, label, false
    FROM (SELECT unnest(features) AS label FROM jira_tickets)
    UNION ALL
    SELECT source, id, CASE source WHEN 'slack' THEN left(content, 200) ELSE title END,
           concat_ws(' ', title, author, content), happened_at, split_part(id, ':', 2), false
    FROM all_sources WHERE NOT is_noise
)
SELECT source, id, title, happened_at, deleted FROM items
WHERE len(list_filter(
    string_split(lower($text), ' '),
    lambda word: NOT contains(lower(title || ' ' || content || ' ' || id), word)
)) = 0
ORDER BY CASE
        WHEN lower(key) = lower($text) OR lower(title) = lower($text) THEN 0
        WHEN starts_with(lower(key), lower($text)) THEN 1
        WHEN contains(lower(title), lower($text)) THEN 2
        ELSE 3
    END,
    deleted,
    list_position(['file', 'feature', 'adr', 'jira', 'meeting', 'commit', 'slack'], source),
    happened_at DESC, length(title), title
LIMIT 12
"""


def _time(when: datetime | None) -> str | None:
    return when.isoformat() + "Z" if when else None


def _event(event: Event) -> dict:
    text = event.text or ""
    return {
        "id": event.id,
        "source": event.source,
        "title": event.title,
        "author": event.author,
        "at": _time(event.happened_at),
        "text": text[:TEXT_LIMIT] + (" [...]" if len(text) > TEXT_LIMIT else ""),
        "status": event.status,
        "guess": event.confidence < 0.9,
        "start": event.steps == 0,
    }


def _story(driver: Driver, db_path: Path, name: str, show_all: bool) -> dict:
    # Opened first, so that why() shares this connection's database instead of opening it again.
    with connect(db_path, read_only=True) as con:
        story = why(driver, db_path, name)
        jira_url = con.execute("SELECT jira_url FROM project").fetchone()[0]
        is_python = con.execute(
            "SELECT count(*) > 0 FROM code_files WHERE path = ?", [story.name]
        ).fetchone()[0]
    shown = most_relevant(story.events, MAX_EVENTS if show_all else FIRST_EVENTS)
    return {
        "name": story.name,
        "events": [_event(event) for event in shown],
        "total": len(story.events),
        "most": MAX_EVENTS,
        "links": links_between(driver, [event.id for event in shown]),
        "open": [_event(event) for event in story.still_open],
        "has_reason": story.has_reason,
        "since": _time(story.loaded_since),
        "jira_url": jira_url,
        "python": is_python,
    }


def _search(db_path: Path, text: str) -> list[dict]:
    text = " ".join(text.replace("\\", "/").split())
    if len(text) < 2:
        return []
    with connect(db_path, read_only=True) as con:
        rows = con.execute(SEARCH, {"text": text}).fetchall()
    return [
        {"source": source, "id": item_id, "title": title, "at": _time(when), "deleted": deleted}
        for source, item_id, title, when, deleted in rows
    ]


def _home(db_path: Path) -> dict:
    """What is loaded, and good places to start."""
    with connect(db_path, read_only=True) as con:
        repo, since = con.execute("SELECT repo, loaded_since FROM project").fetchone()
        counts = con.execute(
            "SELECT source, count(*) FROM all_sources WHERE NOT is_noise GROUP BY source"
        ).fetchall()
        files = con.execute(
            """
            SELECT path, count(DISTINCT commit_id) AS changes
            FROM commit_files JOIN commits ON commits.id = commit_id
            WHERE path NOT IN (SELECT path FROM adrs)  -- those are listed as decisions
            GROUP BY path HAVING arg_max(change, committed_at) <> 'D'
            ORDER BY changes DESC, path LIMIT 8
            """
        ).fetchall()
        decisions = con.execute(
            "SELECT source, id, title, happened_at FROM all_sources "
            "WHERE source IN ('adr', 'meeting') ORDER BY happened_at DESC, id LIMIT 8"
        ).fetchall()
        tickets = con.execute(
            "SELECT 'jira', id, key || ': ' || title, created_at FROM jira_tickets "
            "WHERE resolution IS NULL ORDER BY created_at DESC, id LIMIT 8"
        ).fetchall()

    folder = Path(repo).name

    def items(rows: list[tuple]) -> list[dict]:
        return [dict(zip(("source", "id", "title"), r, strict=False), at=_time(r[3])) for r in rows]

    return {
        # A downloaded repository's folder is named like github.com_apache_kafka.git.
        "project": folder.removesuffix(".git").split("_", 2)[-1]
        if folder.endswith(".git")
        else folder,
        "since": _time(since),
        "counts": dict(counts),
        "files": [{"path": path, "changes": changes} for path, changes in files],
        "decisions": items(decisions),
        "tickets": items(tickets),
    }


def _uses(uses: list[Use]) -> dict:
    ordered = sorted(uses, key=lambda use: use.in_test)
    return {
        "total": len(uses),
        "shown": [
            {
                "path": use.path,
                "line": use.line,
                "inside": use.inside,
                "text": use.text,
                "test": use.in_test,
            }
            for use in ordered[:FIRST_EVENTS]
        ],
    }


def _impact(db_path: Path, name: str) -> dict:
    result = impact(db_path, name)
    return {
        "commit": result.commit[:10],
        "direct": _uses(result.direct),
        "possible": _uses(result.possible),
        "mentions": result.mentions[:20],
        "notes": result.notes,
    }


def answer(driver: Driver, db_path: Path, path: str, query: dict[str, str]) -> tuple[int, object]:
    """Answer one request for data. Returns the HTTP status and what to send as JSON."""
    name = query.get("name", "").strip()
    try:
        match path:
            case "/api/home":
                return 200, _home(db_path)
            case "/api/search":
                return 200, _search(db_path, query.get("text", ""))
            case "/api/story" if name:
                return 200, _story(driver, db_path, name, "all" in query)
            case "/api/impact" if name:
                return 200, _impact(db_path, name)
        return 404, {"error": "There is nothing at this address."}
    except ChronoTraceError as exc:
        return 404, {"error": str(exc)}
    except (DriverError, Neo4jError) as exc:
        problem = f"Neo4j problem ({type(exc).__name__})."
        return 503, {"error": f"{problem} Run `uv run chronotrace doctor` for help."}
    except duckdb.Error:
        return 503, {"error": "The data cannot be read. Run `uv run chronotrace load`."}


def make_server(driver: Driver, db_path: Path, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            # Other websites can point their own name at this computer. Refuse those.
            allowed = {f"{name}:{self.server.server_port}" for name in (HOST, "localhost")}
            if self.headers.get("Host") not in allowed:
                self._send(403, "text/plain", b"Open this page at 127.0.0.1.")
                return
            url = urlsplit(self.path)
            if url.path in FILES:
                name, kind = FILES[url.path]
                self._send(200, kind, (PAGE / name).read_bytes())
                return
            query = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
            status, data = answer(driver, db_path, url.path, query)
            self._send(status, "application/json", json.dumps(data).encode())

        def _send(self, status: int, kind: str, body: bytes) -> None:
            self.send_response(status)
            for name, value in HEADERS.items():
                self.send_header(name, value)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    class Server(ThreadingHTTPServer):
        # On Windows, reuse would let two programs share the port.
        allow_reuse_address = False
        daemon_threads = True

        def handle_error(self, request, client_address) -> None:
            # The browser drops a search that is out of date. That is not worth reporting.
            if not isinstance(sys.exception(), ConnectionError):
                super().handle_error(request, client_address)

    try:
        return Server((HOST, port), Handler)
    except OSError as exc:
        raise ChronoTraceError(
            f"Port {port} is in use, perhaps by another ChronoTrace page. Try --port {port + 1}."
        ) from exc


def serve(settings: Settings, port: int, subject: str | None, ready: Callable[[str], None]) -> None:
    """Run the page until Ctrl+C. `ready` is called with its address."""
    with open_graph(settings) as driver, make_server(driver, settings.duckdb_path, port) as server:
        url = f"http://{HOST}:{server.server_port}/"
        ready(f"{url}?trace={quote(subject)}" if subject else url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

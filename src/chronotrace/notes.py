"""Decisions and actions that an assistant found by reading a meeting's transcript.

Lines marked "Decision:" or "Action:" are found without this. Notes are for everything people say
less formally. Each note must quote the transcript word for word; the quote is checked here, both
when a note is saved and on every load, so a note cannot outlive the words it came from.
"""

import json
import re
from pathlib import Path
from typing import Literal

import duckdb
from pydantic import BaseModel, Field

from chronotrace.errors import ChronoTraceError

# A spoken line: [14:06] Marcus Lee: Sounds good.
SPOKEN = re.compile(r"\[(\d\d:\d\d)\] ([^:]+): (.+)")
METHOD = "meeting_note"
CONFIDENCE = 0.6  # which ticket a decision is about is a judgement, so it is shown as a guess

# Kept between loads, unlike every other table.
SCHEMA = "CREATE TABLE IF NOT EXISTS meeting_notes (meeting_id TEXT PRIMARY KEY, points TEXT)"


class Point(BaseModel):
    kind: Literal["decision", "action"]
    text: str = Field(
        min_length=5,
        max_length=300,
        description="What was decided, or who will do what, in one plain sentence.",
    )
    quote: str = Field(
        min_length=5,
        max_length=500,
        description="The words that settle it, copied exactly from one line of the transcript, "
        "without the time or the speaker's name.",
    )
    about: list[str] = Field(
        default=[],
        max_length=5,
        description="Tickets or ADRs this is about, such as PROJ-140. Only ones you have looked "
        "up. Leave empty if unsure.",
    )


def _plain(text: str) -> str:
    """Ignore differences in spacing and in the style of quotation marks."""
    for fancy, simple in (("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"')):
        text = text.replace(fancy, simple)
    return " ".join(text.split())


def _find_quote(transcript: str, quote: str) -> tuple[int, str]:
    """The line number and speaker of a quote. It must be in exactly one spoken line."""
    wanted = _plain(quote)
    found = [
        (number, spoken[2])
        for number, line in enumerate(transcript.splitlines(), 1)
        if (spoken := SPOKEN.match(line)) and wanted in _plain(spoken[3])
    ]
    if not found:
        raise ChronoTraceError(f'The transcript does not say "{quote}". Copy the words exactly.')
    if len(found) > 1:
        raise ChronoTraceError(f'"{quote}" is said more than once. Quote more of the line.')
    return found[0]


def find_meeting(con, name: str) -> tuple[str, str, str]:
    """The ID, title and transcript of a meeting, from its ID or title."""
    name = name.strip().removeprefix("meeting:")
    rows = con.execute(
        "SELECT id, title, transcript FROM meetings WHERE id = 'meeting:' || $n "
        "OR lower(title) = lower($n) ORDER BY id",
        {"n": name},
    ).fetchall()
    if len(rows) == 1:
        return rows[0]
    if rows:
        raise ChronoTraceError(f"Several meetings match: {', '.join(row[0] for row in rows)}")
    raise ChronoTraceError(f"No meeting called {name}.")


def list_meetings(con) -> list[tuple]:
    """Each meeting's date, ID and title, how many points it has, and whether it has been read."""
    return con.execute(
        """
        SELECT held_at, id, title,
               (SELECT count(*) FROM meeting_points WHERE meeting_id = meetings.id),
               id IN (SELECT meeting_id FROM meeting_notes)
        FROM meetings ORDER BY held_at, id
        """
    ).fetchall()


def _apply(con, meeting_id: str, transcript: str, points: list[Point]) -> list[dict]:
    """Replace a meeting's notes in the loaded data. Returns its links."""
    links = {}
    con.execute(
        "DELETE FROM meeting_points WHERE meeting_id = ? AND quote IS NOT NULL", [meeting_id]
    )
    con.execute("DELETE FROM refs WHERE source_id = ? AND method = ?", [meeting_id, METHOD])
    for point in points:
        line, speaker = _find_quote(transcript, point.quote)
        about = []
        for key in point.about:
            target = con.execute(
                "SELECT id FROM jira_tickets WHERE key = upper($k) "
                "UNION ALL SELECT id FROM adrs WHERE key = upper($k)",
                {"k": re.sub(r"^(jira|adr):", "", key.strip())},
            ).fetchone()
            if not target:
                raise ChronoTraceError(f"There is no ticket or ADR called {key}.")
            about.append(target[0])
            links.setdefault(target[0], _plain(point.quote))
        marked = con.execute(
            "SELECT count(*) FROM meeting_points WHERE meeting_id = ? AND line = ? "
            "AND kind = ? AND quote IS NULL",
            [meeting_id, line, point.kind],
        ).fetchone()[0]
        if not marked:  # a line that says "Decision:" already speaks for itself
            text, quote = _plain(point.text), _plain(point.quote)
            con.execute(
                "INSERT INTO meeting_points VALUES (?, ?, ?, ?, ?, ?, ?)",
                [meeting_id, line, speaker, point.kind, text, quote, about],
            )
    known = {
        row[0]
        for row in con.execute(
            "SELECT target_id FROM refs WHERE source_id = ? AND target_exists", [meeting_id]
        ).fetchall()
    }
    links = {target: quote for target, quote in links.items() if target not in known}
    for target, quote in links.items():
        con.execute(
            "INSERT INTO refs VALUES (?, ?, ?, ?, ?, true)",
            [meeting_id, target, METHOD, CONFIDENCE, quote],
        )
    return [
        {"target": target, "method": METHOD, "confidence": CONFIDENCE, "evidence": quote}
        for target, quote in links.items()
    ]


def save(db_path: Path, meeting: str, points: list[Point]) -> tuple[str, str, list[dict]]:
    """Save what was found in a meeting, replacing earlier notes. Returns its ID, title, links."""
    if not db_path.exists():
        raise ChronoTraceError("Nothing is loaded yet. Run `uv run chronotrace load` first.")
    try:
        con = duckdb.connect(str(db_path))
    except (duckdb.IOException, duckdb.ConnectionException) as exc:
        raise ChronoTraceError("The data is in use. Wait a few seconds and try again.") from exc
    with con:
        meeting_id, title, transcript = find_meeting(con, meeting)
        con.begin()
        try:
            links = _apply(con, meeting_id, transcript, points)
            con.execute(
                "INSERT OR REPLACE INTO meeting_notes VALUES (?, ?)",
                [meeting_id, json.dumps([point.model_dump() for point in points])],
            )
        except Exception:
            con.rollback()
            raise
        con.commit()
    return meeting_id, title, links


def restore(con) -> int:
    """After a load, put saved notes back. Returns how many meetings need to be read again."""
    con.execute(SCHEMA)
    changed = 0
    rows = con.execute(
        "SELECT id, transcript, points FROM meeting_notes JOIN meetings ON id = meeting_id"
    ).fetchall()
    for meeting_id, transcript, points in rows:
        saved, kept = [Point.model_validate(point) for point in json.loads(points)], []
        for point in saved:
            try:
                _find_quote(transcript, point.quote)
            except ChronoTraceError:
                continue  # the transcript was edited since
            # A ticket can be missing from this load and back in the next.
            about = [key for key in point.about if _exists(con, key)]
            kept.append(point.model_copy(update={"about": about}))
        _apply(con, meeting_id, transcript, kept)
        changed += len(kept) < len(saved)
    return changed


def _exists(con, key: str) -> bool:
    key = re.sub(r"^(jira|adr):", "", key.strip()).upper()
    return con.execute(
        "SELECT count(*) > 0 FROM (SELECT key FROM jira_tickets UNION ALL SELECT key FROM adrs) "
        "WHERE key = ?",
        [key],
    ).fetchone()[0]

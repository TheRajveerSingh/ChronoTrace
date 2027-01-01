"""Tell the story behind a file, ticket, ADR, commit or feature.

Neo4j finds what is linked, DuckDB supplies the text.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from neo4j import Driver

from chronotrace.errors import ChronoTraceError
from chronotrace.graph import find_subject, open_tickets, trace
from chronotrace.load import connect

DETAILS = r"""
SELECT s.id, s.source, s.title, s.author, s.happened_at,
       CASE s.source
           WHEN 'slack' THEN s.content
           WHEN 'commit' THEN trim(substr(c.message, length(s.title) + 1), chr(10))
           WHEN 'adr' THEN regexp_replace(
               substr(a.body, strpos(a.body, '## ')), '## (\w+)\n+', '\1: ', 'g'
           )
           WHEN 'jira' THEN j.description
           WHEN 'meeting' THEN (
               SELECT concat_ws(chr(10), string_agg(
                   upper(kind[1]) || kind[2:] || ': ' || text
                   || coalesce(' (' || speaker || ': "' || quote || '")', ''),
                   chr(10) ORDER BY line
               ) FILTER (here),
               CASE WHEN count(*) FILTER (NOT here) > 0
                   THEN '(Other topics were decided too.)' END)
               FROM (
                   -- One meeting covers many topics: keep to the points about this story.
                   SELECT *, coalesce(len(about), 0) = 0 OR list_has_any(about, $story) AS here
                   FROM meeting_points WHERE meeting_id = s.id
               )
           )
       END AS text,
       coalesce(
           j.status || coalesce(' (' || nullif(j.resolution, j.status) || ')', ''), a.status
       ) AS status
FROM all_sources s
LEFT JOIN jira_tickets j ON j.id = s.id
LEFT JOIN adrs a ON a.id = s.id
LEFT JOIN commits c ON c.id = s.id
WHERE list_contains($ids, s.id)
"""


@dataclass(frozen=True)
class Event:
    id: str
    source: str
    title: str
    author: str | None
    happened_at: datetime
    text: str | None
    status: str | None
    confidence: float = 1.0
    steps: int = 0
    rank: int = 0


@dataclass(frozen=True)
class Story:
    name: str
    events: list[Event]
    still_open: list[Event]
    loaded_since: datetime | None = None

    @property
    def has_reason(self) -> bool:
        return any(event.source != "commit" for event in self.events)


def most_relevant(events: list[Event], limit: int) -> list[Event]:
    """Pick the events to show, keeping date order.

    Each commit comes with its direct links: the oldest commit first, then the newest ones.
    More distant links only fill the space that is left.
    """
    ranked = sorted(events, key=lambda e: (max(e.steps - 1, 0), e.rank, e.steps))
    chosen = {event.id for event in ranked[:limit]}
    return [event for event in events if event.id in chosen]


def why(driver: Driver, db_path: Path, name: str) -> Story:
    proper_name, start_ids, similar = find_subject(driver, name)
    if not proper_name:
        with connect(db_path, read_only=True) as con:
            con.execute("SELECT 1 FROM project")  # fails if nothing is loaded yet
        hint = f" Did you mean: {', '.join(similar)}?" if similar else ""
        raise ChronoTraceError(f"Nothing called {name} in the graph.{hint}")

    found = {row["id"]: row for row in trace(driver, start_ids)}
    tickets = [item_id for item_id in found if item_id.startswith("jira:")]
    open_ids = open_tickets(driver, tickets)
    with connect(db_path, read_only=True) as con:
        since = con.execute("SELECT loaded_since FROM project").fetchone()[0]
        rows = con.execute(
            DETAILS, {"ids": list({*found, *open_ids}), "story": list(found)}
        ).fetchall()
    details = {row[0]: row for row in rows}

    if missing := [item_id for item_id in found if item_id not in details]:
        raise ChronoTraceError(
            f"The graph and DuckDB do not match ({missing[0]}). Run `uv run chronotrace load`."
        )
    return Story(
        name=proper_name,
        events=[
            Event(*details[i], confidence=row["confidence"], steps=row["steps"], rank=row["rank"])
            for i, row in found.items()
        ],
        still_open=[Event(*details[i]) for i in open_ids if i in details],
        loaded_since=since,
    )

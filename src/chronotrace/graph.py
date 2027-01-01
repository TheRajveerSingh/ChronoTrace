"""Build the Neo4j graph from DuckDB, and follow its links.

DuckDB holds the full text. Neo4j holds IDs, short names, dates and links, so the graph
can always be rebuilt from DuckDB.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from neo4j import Driver, GraphDatabase
from neo4j.exceptions import AuthError, DriverError, Neo4jError

from chronotrace.config import Settings
from chronotrace.errors import ChronoTraceError
from chronotrace.load import connect
from chronotrace.notes import METHOD

# A ticket with more links than this is an umbrella for unrelated work: show it, but do not
# follow it further.
MAX_LINKS = 25
# "Still open in the same feature" only helps while the list is short.
MAX_OPEN_TICKETS = 15
FOLLOW = "MENTIONS|LIKELY_FROM|REPLIES_TO|SUPERSEDES"

# Each query returns the node's id first; the other columns become properties.
NODES = {
    "Feature": "SELECT DISTINCT 'feature:' || label AS id, label AS name "
    "FROM (SELECT unnest(features) AS label FROM jira_tickets)",
    "Employee": "SELECT 'person:' || id AS id, name, role FROM people",
    "File": "SELECT 'file:' || path AS id, path AS name, path, "
    "arg_max(change, committed_at) <> 'D' AS active "
    "FROM commit_files JOIN commits ON commits.id = commit_id GROUP BY path "
    "UNION ALL SELECT 'file:' || path, path, path, true FROM code_files "
    "WHERE path NOT IN (SELECT path FROM commit_files)",
    "Commit": "SELECT id, split_part(message, chr(10), 1) AS name, hash, "
    "committed_at AS happened_at FROM commits",
    "JiraTicket": "SELECT id, key || ': ' || title AS name, key, status, resolution, "
    "created_at AS happened_at FROM jira_tickets",
    "ADR": "SELECT id, key || ': ' || title AS name, key, status, "
    "decided_at AS happened_at FROM adrs",
    "Meeting": "SELECT id, title AS name, held_at AS happened_at FROM meetings",
    "SlackMessage": "SELECT id, CASE WHEN length(text) > 60 THEN left(text, 57) || '...' "
    "ELSE text END AS name, channel, sent_at AS happened_at "
    "FROM slack_messages WHERE NOT is_noise",
}

# (type, from label, to label, query). The first two columns are the ends of the link.
_REFS = (
    "SELECT source_id AS a, target_id AS b, method, confidence, evidence FROM refs "
    "WHERE target_exists AND method {} 'shared_context'"
)
_ANY = "Commit|JiraTicket|ADR|Meeting|SlackMessage"
LINKS = [
    (
        "HAS_TICKET",
        "Feature",
        "JiraTicket",
        "SELECT 'feature:' || unnest(features) AS a, id AS b FROM jira_tickets",
    ),
    (
        "TOUCHES",
        "Commit",
        "File",
        "SELECT commit_id AS a, 'file:' || path AS b, change FROM commit_files",
    ),
    (
        "USES",
        "File",
        "File",
        "SELECT 'file:' || path AS a, 'file:' || target_path AS b, count(*) AS times "
        "FROM code_uses WHERE certain AND path <> target_path GROUP BY path, target_path",
    ),
    (
        "RENAMED_FROM",
        "File",
        "File",
        "SELECT DISTINCT 'file:' || path AS a, 'file:' || old_path AS b FROM commit_files "
        "WHERE change = 'R'",
    ),
    (
        "DOCUMENTED_IN",
        "ADR",
        "File",
        "SELECT id AS a, 'file:' || path AS b FROM adrs",
    ),
    (
        "SUPERSEDES",
        "ADR",
        "ADR",
        "SELECT 'adr:' || regexp_extract(status, 'Superseded by (ADR-\\d+)', 1) AS a, id AS b "
        "FROM adrs WHERE status LIKE 'Superseded by ADR-%'",
    ),
    (
        "REPLIES_TO",
        "SlackMessage",
        "SlackMessage",
        "SELECT id AS a, thread_id AS b FROM slack_messages WHERE NOT is_noise AND id <> thread_id",
    ),
    ("MENTIONS", _ANY, _ANY, _REFS.format("<>")),
    ("LIKELY_FROM", _ANY, _ANY, _REFS.format("=")),
    (
        "AUTHORED_BY",
        "Commit",
        "Employee",
        "SELECT id AS a, 'person:' || author AS b FROM commits",
    ),
    (
        "SENT_BY",
        "SlackMessage",
        "Employee",
        "SELECT id AS a, 'person:' || author AS b FROM slack_messages "
        "WHERE NOT is_noise AND author IS NOT NULL",
    ),
    (
        "REPORTED_BY",
        "JiraTicket",
        "Employee",
        "SELECT id AS a, 'person:' || reporter AS b FROM jira_tickets WHERE reporter IS NOT NULL",
    ),
    (
        "ASSIGNED_TO",
        "JiraTicket",
        "Employee",
        "SELECT id AS a, 'person:' || assignee AS b FROM jira_tickets WHERE assignee IS NOT NULL",
    ),
    (
        "ATTENDED_BY",
        "Meeting",
        "Employee",
        "SELECT m.id AS a, 'person:' || p.id AS b "
        "FROM meetings m JOIN people p ON list_contains(m.attendees, p.name)",
    ),
]


@contextmanager
def open_graph(settings: Settings) -> Iterator[Driver]:
    try:
        with GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password),
            connection_timeout=5,
            max_transaction_retry_time=5,
            # Neo4j warns about every kind of link that this project happens not to have.
            notifications_min_severity="OFF",
        ) as driver:
            driver.verify_connectivity()
            yield driver
    except (AuthError, DriverError, Neo4jError) as exc:
        raise ChronoTraceError(
            f"Neo4j problem ({type(exc).__name__}). Run `uv run chronotrace doctor` for help."
        ) from exc


def _rows(con, sql: str) -> list[dict]:
    result = con.execute(sql)
    names = [column[0] for column in result.description]
    return [dict(zip(names, row, strict=True)) for row in result.fetchall()]


def build_graph(driver: Driver, db_path: Path) -> tuple[int, int]:
    """Replace the graph with what is in DuckDB. Returns the number of nodes and links."""
    with connect(db_path, read_only=True) as con:
        nodes = {label: _rows(con, sql) for label, sql in NODES.items()}
        links = [(kind, a, b, _rows(con, sql)) for kind, a, b, sql in LINKS]

    for label in NODES:
        driver.execute_query(
            f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.id IS UNIQUE"
        )

    def replace(tx) -> tuple[int, int]:
        # Only our own labels are removed; anything else in the database is left alone.
        tx.run(f"MATCH (n:{'|'.join(NODES)}) DETACH DELETE n").consume()
        node_count = link_count = 0
        for label, rows in nodes.items():
            result = tx.run(f"UNWIND $rows AS row CREATE (n:{label}) SET n = row", rows=rows)
            node_count += result.consume().counters.nodes_created
        for kind, source, target, rows in links:
            data = [{"a": row.pop("a"), "b": row.pop("b"), "props": row} for row in map(dict, rows)]
            result = tx.run(
                f"UNWIND $rows AS row "
                f"MATCH (a:{source} {{id: row.a}}) MATCH (b:{target} {{id: row.b}}) "
                f"CREATE (a)-[r:{kind}]->(b) SET r = row.props",
                rows=data,
            )
            link_count += result.consume().counters.relationships_created
        return node_count, link_count

    with driver.session() as session:
        return session.execute_write(replace)


def find_subject(driver: Driver, name: str) -> tuple[str | None, list[str], list[str]]:
    """Work out what a name means. Returns its proper name, where to start, and similar files."""
    name = name.strip().replace("\\", "/").removeprefix("./")
    records, _, _ = driver.execute_query(
        """
        MATCH (f:Feature)-[:HAS_TICKET]->(t:JiraTicket) WHERE toLower(f.name) = toLower($name)
        RETURN f.name AS name, collect(t.id) AS ids
        UNION
        MATCH (n:JiraTicket|ADR) WHERE n.key = toUpper($name)
        RETURN n.name AS name, [n.id] AS ids
        UNION
        MATCH (c:Commit) WHERE size($name) >= 7 AND c.hash STARTS WITH toLower($name)
        RETURN c.name AS name, [c.id] AS ids
        UNION
        MATCH (n:Meeting|SlackMessage) WHERE n.id = $name
        RETURN n.name AS name, [n.id] AS ids
        """,
        name=name.removeprefix("commit:").removeprefix("jira:").removeprefix("adr:"),
    )
    if len(records) == 1:
        return records[0]["name"], records[0]["ids"], []

    records, _, _ = driver.execute_query(
        "MATCH (f:File) WHERE f.path = $name OR f.path ENDS WITH '/' + $name "
        "OR toLower(f.path) CONTAINS toLower($name) "
        # Where the file is now, if it was moved after this path was last used.
        "OPTIONAL MATCH (now:File {active: true})-[:RENAMED_FROM*1..5]->(f) WHERE NOT f.active "
        "WITH f, min(now.path) AS moved_to "
        "RETURN f.path AS path, coalesce(moved_to, f.path) AS current, f.active AS active "
        "ORDER BY f.path <> $name, NOT f.path ENDS WITH '/' + $name, NOT f.active, path LIMIT 20",
        name=name,
    )
    paths = list(dict.fromkeys(record["current"] for record in records))
    exact = [record["current"] for record in records if record["path"] == name]
    endings = [record for record in records if record["path"].endswith("/" + name)]
    # Prefer files that still exist over deleted ones with the same name.
    alive = [record["current"] for record in endings if record["active"]]
    matches = exact or alive or list({record["current"] for record in endings})
    if len(matches) == 1:
        return matches[0], [f"file:{matches[0]}"], []
    return None, [], paths


def trace(driver: Driver, start_ids: list[str], max_steps: int = 4) -> list[dict]:
    """Everything linked to the starting points, oldest first.

    A file starts at its commits, including those made before it was renamed. Each result has:
    steps       how many links it is from a start
    confidence  the lowest of any link on the way, so an early guess is not hidden
    rank        how important its start is: the oldest first (why it exists), then the newest
    """
    records, _, _ = driver.execute_query(
        f"""
        MATCH (s:File|{_ANY}) WHERE s.id IN $ids
        OPTIONAL MATCH (s)-[:RENAMED_FROM*0..5]->(:File)<-[:TOUCHES]-(c:Commit)
        WITH DISTINCT coalesce(c, s) AS start
        RETURN start.id AS id, start.happened_at AS date ORDER BY date, id
        """,
        ids=start_ids,
    )
    starts = [record.data() for record in records]
    found = {
        start["id"]: start | {"steps": 0, "confidence": 1.0, "rank": rank}
        for rank, start in enumerate(starts[:1] + starts[:0:-1])
    }

    edge = list(found)
    for steps in range(1, max_steps + 1):
        records, _, _ = driver.execute_query(
            f"""
            UNWIND $ids AS id
            MATCH (a:{_ANY} {{id: id}})
            WHERE $first OR COUNT {{ (a)-[:{FOLLOW}]-() }} <= $most
            MATCH (a)-[r:{FOLLOW}]-(b)
            WHERE $first OR NOT (a:Meeting AND coalesce(r.method, '') = $note)
            RETURN a.id AS a, b.id AS id, b.happened_at AS date,
                   coalesce(r.confidence, 1.0) AS confidence,
                   b:Meeting AND coalesce(r.method, '') = $note AS ends
            """,
            ids=edge,
            first=steps == 1,
            most=MAX_LINKS,
            note=METHOD,
        )
        reached: dict[str, dict] = {}
        for record in records:
            came_from = found[record["a"]]
            new = {
                "id": record["id"],
                "date": record["date"],
                "steps": steps,
                "confidence": min(record["confidence"], came_from["confidence"]),
                "rank": came_from["rank"],
                "ends": record["ends"],
            }
            old = reached.get(new["id"])
            better = not old or (-new["confidence"], new["rank"]) < (
                -old["confidence"],
                old["rank"],
            )
            if new["id"] not in found and better:
                reached[new["id"]] = new
        found |= reached
        # A meeting covers many topics. Do not go through its notes to unrelated ones.
        edge = [item_id for item_id, item in reached.items() if not item["ends"]]
        if not edge:
            break
    return sorted(found.values(), key=lambda item: (item["date"], item["id"]))


def links_between(driver: Driver, ids: list[str]) -> list[dict]:
    """The links that join the given items to each other, and why each one was made."""
    records, _, _ = driver.execute_query(
        f"""
        MATCH (a:{_ANY})-[r:{FOLLOW}]->(b:{_ANY}) WHERE a.id IN $ids AND b.id IN $ids
        RETURN a.id AS source, b.id AS target, type(r) AS kind, r.method AS method,
               r.evidence AS evidence, coalesce(r.confidence, 1.0) AS confidence
        ORDER BY source, target, kind, evidence
        """,
        ids=ids,
    )
    return [record.data() for record in records]


def set_meeting_links(driver: Driver, meeting_id: str, links: list[dict]) -> None:
    """Replace the links that come from a meeting's notes."""
    driver.execute_query(
        """
        MATCH (m:Meeting {id: $id})
        CALL (m) {
            MATCH (m)-[old:MENTIONS {method: $method}]->() DELETE old
        }
        WITH DISTINCT m
        UNWIND $links AS link
        MATCH (t:JiraTicket|ADR {id: link.target})
        CREATE (m)-[r:MENTIONS]->(t)
        SET r = {method: link.method, confidence: link.confidence, evidence: link.evidence}
        """,
        id=meeting_id,
        method=METHOD,
        links=links,
    )


def open_tickets(driver: Driver, ticket_ids: list[str]) -> list[str]:
    """Unresolved tickets in the same features as the given tickets."""
    records, _, _ = driver.execute_query(
        """
        MATCH (t:JiraTicket)<-[:HAS_TICKET]-(f:Feature)-[:HAS_TICKET]->(o:JiraTicket)
        WHERE t.id IN $ids AND o.resolution IS NULL
        WITH DISTINCT o RETURN o.id AS id ORDER BY o.happened_at
        """,
        ids=ticket_ids,
    )
    return [record["id"] for record in records] if len(records) <= MAX_OPEN_TICKETS else []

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

# Each query returns the node's id first; the other columns become properties.
NODES = {
    "Feature": "SELECT DISTINCT 'feature:' || label AS id, label AS name "
    "FROM (SELECT unnest(labels) AS label FROM jira_tickets)",
    "Employee": "SELECT 'person:' || email AS id, name, email, role FROM people",
    "File": "SELECT 'file:' || path AS id, path AS name, path, "
    "arg_max(change, committed_at) <> 'D' AS active "
    "FROM commit_files JOIN commits ON commits.id = commit_id GROUP BY path",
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
        "SELECT 'feature:' || unnest(labels) AS a, id AS b FROM jira_tickets",
    ),
    (
        "TOUCHES",
        "Commit",
        "File",
        "SELECT commit_id AS a, 'file:' || path AS b, change FROM commit_files",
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
        "SELECT m.id AS a, 'person:' || p.email AS b "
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
        """,
        name=name.removeprefix("commit:").removeprefix("jira:").removeprefix("adr:"),
    )
    if len(records) == 1:
        return records[0]["name"], records[0]["ids"], []

    records, _, _ = driver.execute_query(
        "MATCH (f:File) WHERE f.path = $name OR f.path ENDS WITH '/' + $name "
        "OR toLower(f.path) CONTAINS toLower($name) RETURN f.path AS path "
        "ORDER BY f.path <> $name, path LIMIT 20",
        name=name,
    )
    paths = [record["path"] for record in records]
    matches = [name] if name in paths else [p for p in paths if p.endswith("/" + name)]
    if len(matches) == 1:
        return matches[0], [f"file:{matches[0]}"], []
    return None, [], paths


def trace(driver: Driver, start_ids: list[str], max_steps: int = 4) -> list[dict]:
    """Everything linked to the starting points, oldest first. A file starts at its commits.

    Each result has its number of steps from a start, and the lowest confidence of any
    link on the way, so a guess early in the chain is not hidden by a certain link later.
    """
    records, _, _ = driver.execute_query(
        f"""
        MATCH (s:File|{_ANY}) WHERE s.id IN $ids
        OPTIONAL MATCH (s)<-[:TOUCHES]-(c:Commit)
        WITH DISTINCT coalesce(c, s) AS start
        MATCH p = (start)-[:MENTIONS|LIKELY_FROM|REPLIES_TO|SUPERSEDES*0..{int(max_steps)}]-(n)
        WITH n, length(p) AS steps,
             reduce(low = 1.0, r IN relationships(p) |
                 CASE WHEN coalesce(r.confidence, 1.0) < low THEN r.confidence ELSE low END
             ) AS confidence
        ORDER BY steps, confidence DESC
        WITH n, collect({{steps: steps, confidence: confidence}})[0] AS best
        RETURN n.id AS id, best.steps AS steps, best.confidence AS confidence
        ORDER BY n.happened_at, id
        """,
        ids=start_ids,
    )
    return [record.data() for record in records]


def open_tickets(driver: Driver, ticket_ids: list[str]) -> list[str]:
    """Unresolved tickets in the same features as the given tickets."""
    records, _, _ = driver.execute_query(
        """
        MATCH (t:JiraTicket)<-[:HAS_TICKET]-(:Feature)-[:HAS_TICKET]->(o:JiraTicket)
        WHERE t.id IN $ids AND o.resolution IS NULL
        WITH DISTINCT o RETURN o.id AS id ORDER BY o.happened_at
        """,
        ids=ticket_ids,
    )
    return [record["id"] for record in records]

"""Health checks. Each failure says what to do next."""

from dataclasses import dataclass

import duckdb
from neo4j import GraphDatabase
from neo4j.exceptions import AuthError, DriverError, Neo4jError

from chronotrace.config import Settings
from chronotrace.errors import ChronoTraceError
from chronotrace.slack import Slack


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    fix: str = ""


def check_duckdb(settings: Settings) -> CheckResult:
    try:
        settings.duckdb_path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(settings.duckdb_path)) as con:
            version = con.execute("SELECT version()").fetchone()[0]
    except (duckdb.Error, OSError) as exc:
        return CheckResult(
            "DuckDB",
            False,
            str(exc).splitlines()[0],
            "Close any other program using the database file, or change DUCKDB_PATH in .env.",
        )
    return CheckResult("DuckDB", True, f"{version} at {settings.duckdb_path}")


def check_neo4j(settings: Settings) -> CheckResult:
    if not settings.neo4j_password:
        return CheckResult(
            "Neo4j",
            False,
            "NEO4J_PASSWORD is not set",
            "Copy .env.example to .env and choose a password.",
        )
    try:
        with GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password),
            connection_timeout=5,
            max_transaction_retry_time=5,
        ) as driver:
            driver.verify_connectivity()
            records, _, _ = driver.execute_query(
                "CALL dbms.components() YIELD versions RETURN versions[0] AS version"
            )
    except AuthError:
        return CheckResult(
            "Neo4j",
            False,
            "Username or password rejected",
            "Use the password Neo4j was first started with; "
            "editing .env later does not change it inside the database.",
        )
    except (DriverError, Neo4jError, ValueError) as exc:
        return CheckResult(
            "Neo4j",
            False,
            f"Cannot connect to {settings.neo4j_uri} ({type(exc).__name__})",
            "Open Docker Desktop, run `docker compose up -d --wait`, then try again.",
        )
    return CheckResult("Neo4j", True, f"{records[0]['version']} at {settings.neo4j_uri}")


def check_slack(settings: Settings) -> CheckResult:
    try:
        with Slack(settings.slack_token) as slack:
            return CheckResult("Slack", True, f"connected to {slack.team()}")
    except ChronoTraceError as exc:
        return CheckResult("Slack", False, str(exc), "Check SLACK_BOT_TOKEN in .env.")


def run_checks(settings: Settings) -> list[CheckResult]:
    checks = [check_duckdb(settings), check_neo4j(settings)]
    return [*checks, check_slack(settings)] if settings.slack_token else checks

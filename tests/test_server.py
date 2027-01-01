import asyncio
import sys

import pytest
from mcp import Client, StdioServerParameters

from chronotrace.config import ROOT
from chronotrace.load import load
from chronotrace.sample import SAMPLE_DIR, build_sample_repo
from chronotrace.server import _clip


@pytest.fixture(scope="module")
def environment(tmp_path_factory):
    folder = tmp_path_factory.mktemp("server")
    build_sample_repo(folder / "repo")
    load(folder / "test.duckdb", SAMPLE_DIR, folder / "repo")
    return {
        "DUCKDB_PATH": str(folder / "test.duckdb"),
        "NEO4J_URI": "bolt://localhost:1",  # nothing listens here
        "NEO4J_PASSWORD": "unused",
    }


def talk(environment, *calls):
    """Start the server as an assistant would, and return its tools and answers."""

    async def session():
        command = StdioServerParameters(
            command=sys.executable,
            args=["-m", "chronotrace.server"],
            env=environment,
            cwd=ROOT,
        )
        async with Client(command) as client:
            tools = (await client.list_tools()).tools
            return tools, [await client.call_tool(name, args) for name, args in calls]

    return asyncio.run(session())


def test_only_meeting_notes_can_change_anything(environment):
    tools, _ = talk(environment)
    assert {t.name for t in tools} == {
        "trace_timeline",
        "get_decision_history",
        "search_context",
        "get_jira_live",
        "get_blast_radius",
        "read_meeting",
        "save_meeting_notes",
    }
    assert all(t.description for t in tools)
    writers = {t.name for t in tools if not t.annotations.read_only_hint}
    assert writers == {"save_meeting_notes"}


def test_search_over_the_real_protocol(environment):
    dates = {"since": "2024-06-01", "until": "2024-06-30"}
    _, (tax, person, nothing) = talk(
        environment,
        ("search_context", {"text": "tax", **dates}),
        ("search_context", {"text": "sofia rossi"}),
        ("search_context", {"text": "zzz"}),
    )
    assert "5 results" in tax.content[0].text
    assert "PROJ-147" in tax.content[0].text
    assert "Add customer login" in person.content[0].text
    assert "Nothing found" in nothing.content[0].text


def test_a_stopped_neo4j_gives_a_helpful_error(environment):
    _, (result,) = talk(environment, ("trace_timeline", {"subject": "shop/tax.py"}))
    assert result.is_error
    assert "chronotrace doctor" in result.content[0].text


def test_reviewers_survive_shortening():
    message = "x" * 50 + "\n\nReviewers: Ana Diaz <ana@example.com>, Bo Li\n <bo@example.com>"
    assert _clip(message, 20)[-1].strip() == "Reviewers: Ana Diaz, Bo Li"

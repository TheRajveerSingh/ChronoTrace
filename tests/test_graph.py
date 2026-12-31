"""These tests start their own temporary Neo4j, so they never touch your graph."""

import subprocess
import time
import tomllib

import pytest

from chronotrace.config import ROOT, Settings
from chronotrace.errors import ChronoTraceError
from chronotrace.graph import build_graph, find_subject, open_graph
from chronotrace.load import load
from chronotrace.sample import SAMPLE_DIR, build_sample_repo
from chronotrace.why import why

# Questions about one file, and the file a developer would ask about.
FILE_QUESTIONS = {
    "tax-origin": "shop/tax.py",
    "tax-outdated": "shop/tax.py",
    "tax-delay": "shop/tax.py",
    "tax-bug": "shop/tax.py",
    "tax-adr": "shop/tax.py",
    "tax-last-change": "shop/tax.py",
    "login-history": "shop/auth.py",
    "loyalty-why": "shop/loyalty.py",
    "loyalty-delete": "shop/loyalty.py",
    "user-9999": "shop/orders.py",
    "retries": "shop/payments.py",
}


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, encoding="utf-8")


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    try:
        started = docker(
            "run", "--detach", "--rm", "--publish", "127.0.0.1::7687",
            "--env", "NEO4J_AUTH=none", "neo4j:5-community",
        )  # fmt: skip
    except FileNotFoundError:
        pytest.skip("Docker is not installed")
    if started.returncode:
        pytest.skip("Docker is not running")
    container = started.stdout.strip()
    try:
        address = docker("port", container, "7687").stdout.split()[0]
        folder = tmp_path_factory.mktemp("graph")
        settings = Settings(f"bolt://{address}", "", "", folder / "test.duckdb")
        deadline = time.monotonic() + 90
        while True:
            try:
                with open_graph(settings):
                    break
            except ChronoTraceError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)
        hashes = build_sample_repo(folder / "repo")
        load(settings.duckdb_path, SAMPLE_DIR, folder / "repo")
        with open_graph(settings) as driver:
            build_graph(driver, settings.duckdb_path)
            yield driver, settings.duckdb_path, hashes
    finally:
        docker("stop", container)


def test_rebuilding_gives_the_same_graph_and_keeps_other_data(graph):
    driver, db, _ = graph
    driver.execute_query("CREATE (:Unrelated)")
    first = build_graph(driver, db)
    assert build_graph(driver, db) == first
    records, _, _ = driver.execute_query("MATCH (n:Unrelated) RETURN count(n) AS n")
    assert records[0]["n"] == 1


@pytest.mark.parametrize("question_id", FILE_QUESTIONS)
def test_why_finds_the_sources_each_answer_needs(graph, question_id):
    driver, db, hashes = graph
    questions = tomllib.loads((ROOT / "eval/questions.toml").read_text(encoding="utf-8"))
    question = next(q for q in questions["question"] if q["id"] == question_id)
    expected = set()
    for source in question["sources"]:
        kind, key = source.split(":", 1)
        expected.add(f"commit:{hashes[key]}" if kind == "commit" else source)
    story = why(driver, db, FILE_QUESTIONS[question_id])
    assert expected <= {event.id for event in story.events + story.still_open}


def test_no_reason_is_invented(graph):
    driver, db, _ = graph
    assert not why(driver, db, "shop/payments.py").has_reason


def test_guessed_links_are_marked(graph):
    driver, db, _ = graph
    confidence = {e.text: e.confidence for e in why(driver, db, "shop/tax.py").events}
    assert confidence["Approved."] == 0.5


def test_file_names_are_forgiving_but_not_guessed(graph):
    driver, db, _ = graph
    assert why(driver, db, "tax.py").name == "shop/tax.py"
    assert why(driver, db, "shop\\tax.py").name == "shop/tax.py"
    with pytest.raises(ChronoTraceError, match="Did you mean: .*shop/tax.py"):
        why(driver, db, "tax")
    with pytest.raises(ChronoTraceError, match="Nothing called"):
        why(driver, db, "nothing.py")


@pytest.mark.parametrize("name", ["PROJ-140", "adr-001", "checkout", "4de29c2"])
def test_tickets_decisions_features_and_commits_can_be_traced(graph, name):
    driver, db, _ = graph
    ids = {event.id for event in why(driver, db, name).events}
    assert {"jira:PROJ-140", "meeting:2024-06-05-pricing-review"} <= ids


def test_a_ticket_that_does_not_exist_is_reported(graph):
    driver, db, _ = graph
    with pytest.raises(ChronoTraceError, match="Nothing called PROJ-999"):
        why(driver, db, "PROJ-999")


def test_a_moved_file_is_found_by_its_old_or_new_name(graph):
    driver, _, _ = graph
    driver.execute_query(
        "CREATE (:File {id: 'file:new/m.py', path: 'new/m.py', active: true})"
        "-[:RENAMED_FROM]->(:File {id: 'file:old/m.py', path: 'old/m.py', active: false})"
    )
    for name in ("m.py", "old/m.py", "new/m.py"):
        assert find_subject(driver, name)[0] == "new/m.py"

import threading

import httpx
import pytest
from neo4j import GraphDatabase

from chronotrace.errors import ChronoTraceError
from chronotrace.load import load
from chronotrace.sample import SAMPLE_DIR, build_sample_repo
from chronotrace.web import make_server


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    """The page's server, with no Neo4j behind it."""
    folder = tmp_path_factory.mktemp("web")
    build_sample_repo(folder / "repo")
    load(folder / "test.duckdb", SAMPLE_DIR, folder / "repo")
    with (
        GraphDatabase.driver("bolt://127.0.0.1:1", max_transaction_retry_time=0) as driver,
        make_server(driver, folder / "test.duckdb", 0) as server,
    ):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}") as client:
            yield client
        server.shutdown()


def search(page, text):
    return [
        (r["source"], r["title"]) for r in page.get("/api/search", params={"text": text}).json()
    ]


def test_the_page_loads_nothing_from_outside(page):
    for path in ("/", "/app.js", "/style.css"):
        response = page.get(path)
        assert response.status_code == 200
        assert "default-src 'none'" in response.headers["content-security-policy"]


def test_only_known_files_are_served(page):
    for path in ("/../web.py", "/web.py", "/%2e%2e/web.py", "/.env"):
        assert page.get(path).status_code == 404


def test_other_websites_cannot_read_the_data(page):
    response = page.get("/api/home", headers={"Host": "evil.example"})
    assert response.status_code == 403
    assert "shop" not in response.text


def test_home_suggests_places_to_start(page):
    home = page.get("/api/home").json()
    assert "shop/tax.py" in [file["path"] for file in home["files"]]
    assert home["tickets"][0]["title"].startswith("PROJ-147")
    assert home["decisions"][0]["title"] == "Pricing review"


def test_search_puts_names_before_mentions(page):
    assert search(page, "tax")[0] == ("file", "shop/tax.py")
    assert search(page, "PROJ-140")[0] == ("jira", "PROJ-140: Charge tax by customer country")
    assert search(page, "checkout")[0] == ("feature", "checkout")


def test_search_needs_every_word_in_any_order(page):
    assert ("jira", "PROJ-140: Charge tax by customer country") in search(page, "COUNTRY tax")
    assert search(page, "tax zzz") == []
    assert search(page, "%") == search(page, "") == []


def test_a_stopped_neo4j_gives_a_helpful_error(page):
    response = page.get("/api/story", params={"name": "shop/tax.py"})
    assert response.status_code == 503
    assert "chronotrace doctor" in response.json()["error"]


def test_a_busy_port_is_explained(page, tmp_path):
    with pytest.raises(ChronoTraceError, match="in use"):
        make_server(None, tmp_path, page.base_url.port)

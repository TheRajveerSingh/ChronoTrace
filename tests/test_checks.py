from chronotrace.checks import check_duckdb, check_neo4j
from chronotrace.config import Settings


def settings(tmp_path, password="secret"):
    # Port 1 is never a Neo4j server, so the connection is refused.
    return Settings("bolt://localhost:1", "neo4j", password, tmp_path / "new" / "test.duckdb")


def test_duckdb_creates_its_folder(tmp_path):
    result = check_duckdb(settings(tmp_path))
    assert result.ok, result.detail


def test_duckdb_reports_a_bad_path(tmp_path):
    bad = Settings("", "", "", tmp_path)  # a folder, not a file
    result = check_duckdb(bad)
    assert not result.ok
    assert result.fix


def test_neo4j_failures_explain_the_fix(tmp_path):
    assert "docker compose up" in check_neo4j(settings(tmp_path)).fix
    assert ".env" in check_neo4j(settings(tmp_path, password="")).fix


def test_password_is_not_printed(tmp_path):
    assert "secret" not in repr(settings(tmp_path))

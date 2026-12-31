import shutil
from datetime import datetime

import duckdb
import pytest

from chronotrace.errors import ChronoTraceError
from chronotrace.load import find, load
from chronotrace.noise import noise_reason
from chronotrace.sample import SAMPLE_DIR, build_sample_repo


@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    folder = tmp_path_factory.mktemp("load")
    build_sample_repo(folder / "repo")
    db = folder / "test.duckdb"
    return db, folder / "repo", load(db, SAMPLE_DIR, folder / "repo")


def query(db, sql):
    with duckdb.connect(str(db), read_only=True) as con:
        return con.execute(sql).fetchall()


@pytest.mark.parametrize("text", ["Approved.", "Use Postgres", "ok use Postgres", "PROJ-140?"])
def test_short_decisions_are_not_noise(text):
    assert noise_reason(text, False, {"sofia"}) is None


@pytest.mark.parametrize("text", ["brb", "thanks", ":tada: :tada:", "thank you Sofia!! :heart:"])
def test_filler_is_noise(text):
    assert noise_reason(text, False, {"sofia"})


def test_counts_and_problems_are_reported(loaded):
    _, _, report = loaded
    assert report.counts == {"adr": 3, "commit": 9, "jira": 7, "meeting": 2, "slack": 25}
    assert report.duplicates == 1
    assert [target for _, target in report.missing] == ["jira:PROJ-999"]


def test_loading_again_changes_nothing(loaded):
    db, repo, report = loaded
    before = query(db, "SELECT * FROM refs ORDER BY ALL")
    assert load(db, SAMPLE_DIR, repo) == report
    assert query(db, "SELECT * FROM refs ORDER BY ALL") == before


def test_failed_load_keeps_the_old_data(loaded, tmp_path):
    db, repo, _ = loaded
    broken = tmp_path / "data"
    shutil.copytree(SAMPLE_DIR, broken)
    (broken / "meetings" / "2024-06-05-pricing-review.md").write_text("no fields here")
    with pytest.raises(ChronoTraceError, match="Attendees"):
        load(db, broken, repo)
    assert query(db, "SELECT count(*) FROM all_sources") == [(46,)]


def test_replies_in_useful_threads_are_kept(loaded):
    rows = query(loaded[0], "SELECT text FROM slack_messages WHERE NOT is_noise")
    kept = {text for (text,) in rows}
    assert {"Approved.", "ok"} <= kept
    assert not {"brb", "thanks", "Build #212 passed on main"} & kept


def test_references_link_sources(loaded):
    links = set(query(loaded[0], "SELECT split_part(source_id, ':', 1), target_id FROM refs"))
    assert ("commit", "jira:PROJ-101") in links
    assert ("commit", "adr:ADR-003") in links
    assert ("slack", "jira:PROJ-140") in links
    assert ("meeting", "adr:ADR-001") in links


def test_find_includes_the_whole_last_day(loaded):
    day = datetime(2024, 6, 5)
    assert [row[1] for row in find(loaded[0], "TAX", day, day)] == ["meeting"]


def test_find_before_loading_says_what_to_do(tmp_path):
    with pytest.raises(ChronoTraceError, match="chronotrace load"):
        find(tmp_path / "none.duckdb", "tax")
    duckdb.connect(str(tmp_path / "empty.duckdb")).close()
    with pytest.raises(ChronoTraceError, match="chronotrace load"):
        find(tmp_path / "empty.duckdb", "tax")

import shutil

import duckdb
import pytest
from pydantic import ValidationError

from chronotrace.errors import ChronoTraceError
from chronotrace.load import find, load
from chronotrace.notes import Point, list_meetings, save
from chronotrace.sample import SAMPLE_DIR, build_sample_repo

MEETING = "meeting:2024-06-27-release-check-in"


@pytest.fixture
def informal(tmp_path):
    """The sample with an extra meeting that marks no decisions."""
    build_sample_repo(tmp_path / "repo")
    folder = tmp_path / "meetings"
    shutil.copytree(SAMPLE_DIR / "informal_meetings", folder)
    db = tmp_path / "test.duckdb"

    def reload():
        return load(db, SAMPLE_DIR, tmp_path / "repo", meetings=folder)

    reload()
    return db, folder / "2024-06-27-release-check-in.md", reload


def query(db, sql, *values):
    with duckdb.connect(str(db), read_only=True) as con:
        return con.execute(sql, values).fetchall()


def notes(db):
    return query(
        db,
        "SELECT line, speaker, kind, text, quote FROM meeting_points "
        "WHERE meeting_id = ? ORDER BY line",
        MEETING,
    )


def decision(quote="Those two first.", about=("PROJ-140",), **more):
    text = "Charge local VAT in France and Germany first."
    return Point(**{"kind": "decision", "text": text, "quote": quote, "about": about} | more)


def test_notes_are_found_linked_and_kept(informal):
    db, _, reload = informal
    assert notes(db) == []
    save(db, "release check-in", [decision()])
    expected = [(13, "Marcus Lee", "decision", decision().text, "Those two first.")]
    links = "SELECT target_id, confidence, evidence FROM refs WHERE method = 'meeting_note'"
    for _ in range(2):
        assert notes(db) == expected
        assert query(db, links) == [("jira:PROJ-140", 0.6, "Those two first.")]
        assert [row[2] for row in find(db, "charge local vat")] == ["Release check-in"]
        assert reload().changed_meetings == 0
    with duckdb.connect(str(db)) as con:
        assert {row[1]: row[4] for row in list_meetings(con)}[MEETING]


@pytest.mark.parametrize(
    ("quote", "problem"),
    [
        ("We will charge local VAT everywhere", "does not say"),
        ("Attendees: Priya Nair", "does not say"),  # not something a person said
        ("Berlin customer", "more than once"),
        ("those two first.", "does not say"),
    ],
)
def test_a_quote_that_was_not_said_is_refused(informal, quote, problem):
    db, _, _ = informal
    with pytest.raises(ChronoTraceError, match=problem):
        save(db, MEETING, [decision(), decision(quote)])
    assert notes(db) == []  # nothing is half saved


def test_curly_quotation_marks_and_spaces_do_not_matter(informal):
    db, _, _ = informal
    save(db, MEETING, [decision("Yeah,  let’s do that.")])
    assert notes(db)[0][0] == 13


def test_an_unknown_ticket_is_refused(informal):
    with pytest.raises(ChronoTraceError, match="PROJ-999"):
        save(informal[0], MEETING, [decision(about=["PROJ-999"])])


def test_an_edited_transcript_drops_what_it_no_longer_says(informal):
    db, file, reload = informal
    save(db, MEETING, [decision(), decision("Leave it in.", about=[])])
    original = file.read_text(encoding="utf-8")
    file.write_text(original.replace("Those two first.", "Or maybe not."), encoding="utf-8")
    assert reload().changed_meetings == 1
    assert [row[4] for row in notes(db)] == ["Leave it in."]
    file.write_text(original, encoding="utf-8")
    assert reload().changed_meetings == 0
    assert len(notes(db)) == 2


def test_marked_lines_are_not_repeated(informal):
    db, _, _ = informal
    marked = "charge tax by the customer's country instead of the flat 20%."
    save(db, "Pricing review", [decision(marked)])
    counted = "SELECT count(*) FROM meeting_points WHERE line = 10 AND kind = 'decision'"
    assert query(db, counted + " AND meeting_id = 'meeting:2024-06-05-pricing-review'") == [(1,)]


def test_only_decisions_and_actions_can_be_saved():
    with pytest.raises(ValidationError):
        decision(kind="idea")

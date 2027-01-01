import json
import shutil
import subprocess
import sys

import pytest

from chronotrace.impact import impact
from chronotrace.load import connect, load
from chronotrace.sample import DEMO_DIR, build_demo_repo

CODE = DEMO_DIR / "code"


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    hashes = build_demo_repo(folder / "repo")
    report = load(folder / "demo.duckdb", DEMO_DIR / "records", folder / "repo")
    return folder, hashes, report


def files(folder):
    return {
        file.relative_to(folder).as_posix(): file.read_text(encoding="utf-8")
        for file in folder.rglob("*")
        if file.is_file() and not {".git", "__pycache__"} & set(file.parts)
    }


def app_tests(folder):
    return subprocess.run(
        [sys.executable, "-B", "-m", "unittest"], cwd=folder, capture_output=True, text=True
    )


def results(folder):
    """(passenger's refund, operator's share) for cancelling a £30 trip 30 hours ahead."""
    script = """
import json
from rideline import booking, cancellation, payouts, store
from tests.helpers import NOW, new_db, new_trip

found = {}
for operator in ("OP-101", "OP-102"):
    db = new_db()
    trip = new_trip(db, 30, operator)
    number = booking.hold_seat(db, trip, "Maya", "07700 900123", NOW)
    booking.confirm(db, number, NOW)
    refund = cancellation.cancel(db, store.get_booking(db, number), NOW)
    found[operator] = [refund, payouts.operator_share(trip, store.get_booking(db, number))]
print(json.dumps(found))
"""
    output = subprocess.run(
        [sys.executable, "-B", "-c", script], cwd=folder, capture_output=True, text=True, check=True
    )
    return json.loads(output.stdout)


def test_history_ends_at_the_code_in_the_folder(demo):
    folder, hashes, _ = demo
    assert files(folder / "repo") == files(CODE)
    assert build_demo_repo(folder / "again") == hashes


def test_records_load_completely(demo):
    _, hashes, report = demo
    assert report.counts["commit"] == len(hashes)
    assert report.missing == []


def test_the_story_of_the_refund_is_linked(demo):
    folder, _, _ = demo
    with connect(folder / "demo.duckdb", read_only=True) as con:
        links = set(con.execute("SELECT source_id, target_id FROM refs").fetchall())
    meeting = "meeting:2026-08-12-cancellation-policy-review"
    assert {(meeting, "adr:ADR-002"), ("jira:RIDE-38", meeting)} <= links


def test_impact_shows_both_traps(demo):
    database = demo[0] / "demo.duckdb"
    cut_off = impact(database, "rideline/cancellation.py:FREE_CANCELLATION_HOURS")
    assert "rideline/payouts.py" in {use.path for use in cut_off.direct}
    export = impact(database, "rideline/export.py")
    assert all(use.in_test for use in export.direct)
    assert len({use.line for use in export.direct}) == len(export.direct)
    assert any(line.startswith("deploy/crontab") for line in export.mentions)


def test_the_problem_and_both_fixes(tmp_path):
    assert app_tests(CODE).returncode == 0  # the tests pass, although a passenger is short-changed
    assert results(CODE) == {"OP-101": [1500, 1500], "OP-102": [1500, 1500]}

    quick = tmp_path / "quick"
    shutil.copytree(CODE, quick)
    file = quick / "rideline" / "cancellation.py"
    file.write_text(file.read_text(encoding="utf-8").replace("HOURS = 48", "HOURS = 24"))
    assert results(quick) == {"OP-101": [3000, 0], "OP-102": [3000, 0]}  # NorthStar loses its half

    full = tmp_path / "full"
    shutil.copytree(CODE, full)
    subprocess.run(["git", "apply", DEMO_DIR / "solution.patch"], cwd=full, check=True)
    assert app_tests(full).returncode == 0
    assert results(full) == {"OP-101": [1500, 1500], "OP-102": [3000, 0]}

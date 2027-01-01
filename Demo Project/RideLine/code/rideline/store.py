"""Saves trips and bookings in SQLite."""

import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from rideline.models import Booking, Trip

DEFAULT_PATH = Path(tempfile.gettempdir()) / "rideline.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY, operator_id TEXT, origin TEXT, destination TEXT,
    departs_at TEXT, price INTEGER, seats INTEGER
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY, trip_id INTEGER, passenger TEXT, phone TEXT, price INTEGER,
    status TEXT, held_at TEXT, cancelled_at TEXT, refund INTEGER DEFAULT 0
);
"""


def connect(path=None, fresh=False):
    db = sqlite3.connect(path or os.environ.get("RIDELINE_DB", DEFAULT_PATH))
    db.row_factory = sqlite3.Row
    if fresh:
        db.executescript("DROP TABLE IF EXISTS trips; DROP TABLE IF EXISTS bookings;")
    db.executescript(SCHEMA)
    return db


def _time(text):
    return datetime.fromisoformat(text) if text else None


def _trip(row):
    return Trip(**{**dict(row), "departs_at": _time(row["departs_at"])})


def _booking(row):
    times = {name: _time(row[name]) for name in ("held_at", "cancelled_at")}
    return Booking(**{**dict(row), **times})


def add_trip(db, operator_id, origin, destination, departs_at, price, seats=40):
    with db:
        return db.execute(
            "INSERT INTO trips (operator_id, origin, destination, departs_at, price, seats) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (operator_id, origin, destination, departs_at.isoformat(), price, seats),
        ).lastrowid


def get_trip(db, trip_id):
    row = db.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
    return _trip(row) if row else None


def all_trips(db):
    return [_trip(row) for row in db.execute("SELECT * FROM trips ORDER BY departs_at")]


def add_booking(db, trip, passenger, phone, held_at):
    with db:
        return db.execute(
            "INSERT INTO bookings (trip_id, passenger, phone, price, status, held_at) "
            "VALUES (?, ?, ?, ?, 'held', ?)",
            (trip.id, passenger, phone, trip.price, held_at.isoformat()),
        ).lastrowid


def get_booking(db, booking_id):
    row = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    return _booking(row) if row else None


def all_bookings(db):
    return [_booking(row) for row in db.execute("SELECT * FROM bookings ORDER BY id")]


def mark_paid(db, booking_id):
    with db:
        db.execute("UPDATE bookings SET status = 'paid' WHERE id = ?", (booking_id,))


def mark_cancelled(db, booking_id, cancelled_at, refund):
    with db:
        db.execute(
            "UPDATE bookings SET status = 'cancelled', cancelled_at = ?, refund = ? WHERE id = ?",
            (cancelled_at.isoformat(), refund, booking_id),
        )

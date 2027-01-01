from datetime import datetime, timedelta, timezone

from rideline import store

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def new_db():
    return store.connect(":memory:")


def new_trip(db, hours, operator="OP-101", price=3000, seats=40):
    leaves = NOW + timedelta(hours=hours)
    return store.get_trip(
        db, store.add_trip(db, operator, "Leeds", "Edinburgh", leaves, price, seats)
    )

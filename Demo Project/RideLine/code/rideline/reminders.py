"""Texts passengers the day before they travel. Runs every hour."""

from datetime import datetime, timedelta, timezone

from rideline import store


def due(db, now):
    """The (phone, text) pairs to send for trips leaving 23 to 24 hours from now."""
    messages = []
    for booking in store.all_bookings(db):
        trip = store.get_trip(db, booking.trip_id)
        if trip.operator_id == "OP-000":
            continue
        if booking.status != "paid":
            continue
        if timedelta(hours=23) < trip.departs_at - now <= timedelta(hours=24):
            text = f"Your bus to {trip.destination} leaves tomorrow at {trip.departs_at:%H:%M}."
            messages.append((booking.phone, text))
    return messages


if __name__ == "__main__":
    for phone, text in due(store.connect(), datetime.now(timezone.utc)):
        print(phone, text)  # the text message service reads this

"""Made-up trips and bookings, so the website has something to show."""

from datetime import datetime, timedelta, timezone

from rideline import booking, store

PASSENGER = "Maya Patel"
PHONE = "07700 900123"


def fill(db):
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)

    def trip(operator, origin, destination, hours, price, minutes=10):
        leaves = now + timedelta(hours=hours, minutes=minutes)
        return store.get_trip(
            db, store.add_trip(db, operator, origin, destination, leaves, price)
        )

    booked = [
        trip("OP-102", "Bristol", "Brighton", 30, 2800),
        trip("OP-101", "Leeds", "Edinburgh", 30, 3400),
        trip("OP-103", "Cardiff", "London", 120, 2200),
    ]
    trip("OP-101", "Manchester", "Newcastle", 9, 2600)
    trip("OP-101", "Leeds", "Edinburgh", 54, 3400)
    trip("OP-102", "Brighton", "Southampton", 28, 1500)
    trip("OP-102", "Bristol", "Plymouth", 76, 2400)
    trip("OP-103", "London", "Cardiff", 49, 2200)
    for booked_trip in booked:
        booking_id = booking.hold_seat(db, booked_trip, PASSENGER, PHONE, now)
        booking.confirm(db, booking_id, now)

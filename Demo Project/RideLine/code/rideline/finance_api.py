"""Bookings as JSON, for the finance team's new accounting tool."""

from rideline import payouts, store


def bookings(db):
    result = []
    for booking in store.all_bookings(db):
        trip = store.get_trip(db, booking.trip_id)
        result.append(
            {
                "booking": booking.id,
                "operator": trip.operator_id,
                "price": booking.price,
                "status": booking.status,
                "refund": booking.refund,
                "owed_to_operator": payouts.operator_share(trip, booking),
            }
        )
    return result

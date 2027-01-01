"""What we owe the bus operator for a booking."""

from datetime import timedelta

from rideline.cancellation import FREE_CANCELLATION_HOURS

COMMISSION_PERCENT = 10


def operator_share(trip, booking):
    if booking.status == "held":
        return 0
    if booking.status == "paid":
        return booking.price - booking.price * COMMISSION_PERCENT // 100
    notice = trip.departs_at - booking.cancelled_at
    if notice >= timedelta(hours=FREE_CANCELLATION_HOURS):
        return 0
    return booking.price // 2

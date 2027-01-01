"""Cancelling a booking, and how much the passenger gets back."""

from datetime import timedelta

from rideline import store

FREE_CANCELLATION_HOURS = 48


class TooLate(Exception):
    pass


def refund_amount(trip, price, now):
    """Everything back with enough notice, otherwise half."""
    if now >= trip.departs_at:
        raise TooLate
    if trip.departs_at - now >= timedelta(hours=FREE_CANCELLATION_HOURS):
        return price
    return price // 2


def cancel(db, booking, now):
    refund = refund_amount(store.get_trip(db, booking.trip_id), booking.price, now)
    store.mark_cancelled(db, booking.id, now, refund)
    return refund

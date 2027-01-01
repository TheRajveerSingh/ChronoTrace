"""Holding and selling seats."""

from datetime import timedelta

from rideline import store

HOLD = timedelta(minutes=10)
GRACE = timedelta(minutes=2)


class SoldOut(Exception):
    pass


class HoldExpired(Exception):
    pass


def _is_held(booking, now):
    return booking.status == "held" and now < booking.held_at + HOLD + GRACE


def seats_left(db, trip, now):
    taken = [
        booking
        for booking in store.all_bookings(db)
        if booking.trip_id == trip.id and (booking.status == "paid" or _is_held(booking, now))
    ]
    return trip.seats - len(taken)


def hold_seat(db, trip, passenger, phone, now):
    """Keep a seat while the passenger pays."""
    if seats_left(db, trip, now) < 1:
        raise SoldOut
    return store.add_booking(db, trip, passenger, phone, now)


def confirm(db, booking_id, now):
    """The payment arrived, so the seat is sold."""
    if not _is_held(store.get_booking(db, booking_id), now):
        raise HoldExpired
    store.mark_paid(db, booking_id)

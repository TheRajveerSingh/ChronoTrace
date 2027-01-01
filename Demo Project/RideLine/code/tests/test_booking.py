import unittest
from datetime import timedelta

from rideline import booking
from tests.helpers import NOW, new_db, new_trip


class BookingTest(unittest.TestCase):
    def test_last_seat_is_held_while_paying(self):
        db = new_db()
        trip = new_trip(db, hours=50, seats=1)
        booking.hold_seat(db, trip, "Maya", "07700 900123", NOW)
        with self.assertRaises(booking.SoldOut):
            booking.hold_seat(db, trip, "Sam", "07700 900456", NOW + timedelta(minutes=9))
        booking.hold_seat(db, trip, "Sam", "07700 900456", NOW + timedelta(minutes=13))

    def test_late_payment_is_refused_once_the_seat_is_free(self):
        db = new_db()
        trip = new_trip(db, hours=50, seats=1)
        held = booking.hold_seat(db, trip, "Maya", "07700 900123", NOW)
        with self.assertRaises(booking.HoldExpired):
            booking.confirm(db, held, NOW + timedelta(minutes=13))
        booking.confirm(db, held, NOW + timedelta(minutes=9))
        self.assertEqual(booking.seats_left(db, trip, NOW), 0)

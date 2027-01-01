import unittest

from rideline import booking, cancellation, payouts, store
from tests.helpers import NOW, new_db, new_trip


class PayoutsTest(unittest.TestCase):
    def share(self, hours, cancel):
        db = new_db()
        trip = new_trip(db, hours)
        booking_id = booking.hold_seat(db, trip, "Maya", "07700 900123", NOW)
        booking.confirm(db, booking_id, NOW)
        if cancel:
            cancellation.cancel(db, store.get_booking(db, booking_id), NOW)
        return payouts.operator_share(trip, store.get_booking(db, booking_id))

    def test_operator_gets_the_price_without_our_commission(self):
        self.assertEqual(self.share(hours=100, cancel=False), 2700)

    def test_operator_gets_half_of_a_late_cancellation(self):
        self.assertEqual(self.share(hours=100, cancel=True), 0)
        self.assertEqual(self.share(hours=10, cancel=True), 1500)

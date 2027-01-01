import unittest

from rideline import booking, reminders
from tests.helpers import NOW, new_db, new_trip


class RemindersTest(unittest.TestCase):
    def remind(self, **trip):
        db = new_db()
        booking_id = booking.hold_seat(db, new_trip(db, **trip), "Maya", "07700 900123", NOW)
        booking.confirm(db, booking_id, NOW)
        return len(reminders.due(db, NOW))

    def test_only_the_day_before(self):
        self.assertEqual(self.remind(hours=24), 1)
        self.assertEqual(self.remind(hours=23), 0)
        self.assertEqual(self.remind(hours=30), 0)

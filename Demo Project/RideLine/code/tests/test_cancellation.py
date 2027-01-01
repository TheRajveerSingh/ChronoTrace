import unittest

from rideline import cancellation
from tests.helpers import NOW, new_db, new_trip


class CancellationTest(unittest.TestCase):
    def refund(self, hours):
        return cancellation.refund_amount(new_trip(new_db(), hours), 3000, NOW)

    def test_everything_back_with_48_hours_notice(self):
        self.assertEqual(self.refund(hours=48), 3000)

    def test_half_back_after_that(self):
        self.assertEqual(self.refund(hours=47), 1500)

    def test_nothing_to_cancel_once_the_bus_has_left(self):
        with self.assertRaises(cancellation.TooLate):
            self.refund(hours=0)

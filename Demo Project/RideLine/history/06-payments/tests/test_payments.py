import unittest

from rideline import payments


class PaymentsTest(unittest.TestCase):
    def test_refused_card(self):
        with self.assertRaises(payments.PaymentFailed):
            payments.charge(lambda amount: False, 3000)

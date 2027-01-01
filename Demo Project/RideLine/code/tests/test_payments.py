import unittest

from rideline import payments


class PaymentsTest(unittest.TestCase):
    def test_refused_card(self):
        with self.assertRaises(payments.PaymentFailed):
            payments.charge(lambda amount: False, 3000)

    def test_tries_again_when_there_is_no_answer(self):
        calls = []

        def gateway(amount):
            calls.append(amount)
            if len(calls) < 3:
                raise ConnectionError
            return True

        payments.charge(gateway, 3000, sleep=lambda seconds: None)
        self.assertEqual(calls, [3000] * 3)

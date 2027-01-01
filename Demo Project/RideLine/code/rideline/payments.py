"""Charging cards."""

import time

from rideline.retry import MAX_ATTEMPTS, WAIT_SECONDS


class PaymentFailed(Exception):
    pass


def charge(gateway, amount, sleep=time.sleep):
    """Ask the card company for the money, trying again if it does not answer."""
    for attempt in range(MAX_ATTEMPTS):
        try:
            approved = gateway(amount)
        except ConnectionError:
            if attempt + 1 < MAX_ATTEMPTS:
                sleep(WAIT_SECONDS[attempt])
            continue
        if not approved:
            raise PaymentFailed
        return
    raise PaymentFailed


def demo_gateway(amount):
    """Stands in for the card company, and approves everything."""
    return True

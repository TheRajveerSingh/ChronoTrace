"""Charging cards."""



class PaymentFailed(Exception):
    pass


def charge(gateway, amount):
    """Ask the card company for the money."""
    if not gateway(amount):
        raise PaymentFailed


def demo_gateway(amount):
    """Stands in for the card company, and approves everything."""
    return True

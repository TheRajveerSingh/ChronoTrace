MAX_RETRIES = 3


def charge(gateway, amount):
    for attempt in range(MAX_RETRIES):
        if gateway.charge(amount):
            return True
    return False

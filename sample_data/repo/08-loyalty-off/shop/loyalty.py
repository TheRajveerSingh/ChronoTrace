ENABLED = False
POINTS = {}


def add_points(user_id, order_total):
    if ENABLED:
        POINTS[user_id] = POINTS.get(user_id, 0) + int(order_total)

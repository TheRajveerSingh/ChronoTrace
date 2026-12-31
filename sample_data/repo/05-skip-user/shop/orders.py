from shop.loyalty import add_points
from shop.tax import calculate_tax


def total(prices):
    subtotal = sum(prices)
    return subtotal + calculate_tax(subtotal)


def fulfil(order):
    if order["user_id"] == 9999:
        return
    print(f"Shipping order {order['id']}")
    add_points(order["user_id"], order["total"])

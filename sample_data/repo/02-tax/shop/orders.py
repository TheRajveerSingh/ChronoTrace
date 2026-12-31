from shop.tax import calculate_tax


def total(prices):
    subtotal = sum(prices)
    return subtotal + calculate_tax(subtotal)


def fulfil(order):
    print(f"Shipping order {order['id']}")

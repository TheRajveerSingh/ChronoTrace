"""Writes all bookings to a CSV file for the finance team."""

import csv
import sys

from rideline import payouts, store


def write(db, file):
    rows = csv.writer(file, lineterminator="\n")
    rows.writerow(["booking", "operator", "price", "status", "refund", "owed_to_operator"])
    for booking in store.all_bookings(db):
        trip = store.get_trip(db, booking.trip_id)
        owed = payouts.operator_share(trip, booking)
        rows.writerow(
            [booking.id, trip.operator_id, booking.price, booking.status, booking.refund, owed]
        )


if __name__ == "__main__":
    with open(sys.argv[1], "w", newline="") as output:
        write(store.connect(), output)

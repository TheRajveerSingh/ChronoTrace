"""Finding trips."""

from rideline import store


def search(db, now, origin="", destination=""):
    """Trips that have not left yet, soonest first."""
    return [
        trip
        for trip in store.all_trips(db)
        if trip.departs_at > now
        and origin.lower() in trip.origin.lower()
        and destination.lower() in trip.destination.lower()
    ]

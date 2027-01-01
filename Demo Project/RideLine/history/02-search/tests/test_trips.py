import unittest

from rideline import trips
from tests.helpers import NOW, new_db, new_trip


class TripsTest(unittest.TestCase):
    def test_hides_trips_that_left(self):
        db = new_db()
        new_trip(db, hours=-1)
        later = new_trip(db, hours=5)
        self.assertEqual(trips.search(db, NOW), [later])
        self.assertEqual(trips.search(db, NOW, origin="lee"), [later])
        self.assertEqual(trips.search(db, NOW, origin="York"), [])

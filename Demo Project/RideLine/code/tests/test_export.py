import io
import unittest

from rideline import booking, export
from tests.helpers import NOW, new_db, new_trip


class ExportTest(unittest.TestCase):
    def test_one_row_per_booking(self):
        db, output = new_db(), io.StringIO()
        booking_id = booking.hold_seat(db, new_trip(db, 50), "Maya", "07700 900123", NOW)
        booking.confirm(db, booking_id, NOW)
        export.write(db, output)
        self.assertEqual(output.getvalue().splitlines()[1], "1,OP-101,3000,paid,0,2700")

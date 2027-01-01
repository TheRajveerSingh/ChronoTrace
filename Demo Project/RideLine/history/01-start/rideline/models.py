"""The things RideLine works with. Money is in pence, times are in UTC."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Operator:
    id: str
    name: str


@dataclass(frozen=True)
class Trip:
    id: int
    operator_id: str
    origin: str
    destination: str
    departs_at: datetime
    price: int
    seats: int


@dataclass(frozen=True)
class Booking:
    id: int
    trip_id: int
    passenger: str
    phone: str
    price: int
    status: str  # held, paid or cancelled
    held_at: datetime
    cancelled_at: datetime | None
    refund: int

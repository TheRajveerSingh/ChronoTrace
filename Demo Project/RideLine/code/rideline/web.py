"""The website."""

import json
import re
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from rideline import (
    booking,
    cancellation,
    demo_data,
    finance_api,
    payments,
    payouts,
    store,
    trips,
)
from rideline.operators import OPERATORS

PORT = 8800
PAGES = Path(__file__).parent / "pages"


def pounds(pence):
    return f"£{pence / 100:.2f}"


def notice(trip, now):
    hours = int((trip.departs_at - now).total_seconds() // 3600)
    return f"in {hours} hours" if hours < 72 else f"in {hours // 24} days"


def page(title, body):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} - RideLine</title><link rel="stylesheet" href="/style.css"></head>
<body><header><div><a class="brand" href="/">RideLine</a><a href="/">Trips</a>
<a href="/bookings">My bookings</a><a href="/payouts">Operator payouts</a></div></header>
<main><h1>{title}</h1>{body}</main></body></html>"""


def describe(trip, now):
    return f"""<div class="where"><strong>{escape(trip.origin)} to {escape(trip.destination)}</strong>
<p class="muted">{OPERATORS[trip.operator_id].name} · {trip.departs_at:%a %d %b, %H:%M}
· leaves {notice(trip, now)}</p></div>"""


def trips_page(db, now, origin, destination):
    form = f"""<form class="row" style="margin: 0 0 20px">
<input name="from" aria-label="From" placeholder="From" value="{escape(origin)}">
<input name="to" aria-label="To" placeholder="To" value="{escape(destination)}">
<button class="button">Search</button></form>"""
    cards = ""
    for trip in trips.search(db, now, origin, destination):
        cards += f"""<form class="card trip" method="post" action="/trips/{trip.id}/book">
{describe(trip, now)}<span class="muted">{booking.seats_left(db, trip, now)} seats left</span>
<span class="price">{pounds(trip.price)}</span><button class="button">Book</button></form>"""
    hold = '<p class="muted">We keep your seat for 10 minutes while you pay.</p>'
    return page("Where to?", form + (cards or "<p>No trips found.</p>") + hold)


def bookings_page(db, now):
    cards = ""
    for item in store.all_bookings(db):
        trip = store.get_trip(db, item.trip_id)
        if item.status == "cancelled":
            action = f'<span class="muted">Cancelled, {pounds(item.refund)} refunded</span>'
        elif trip.departs_at > now:
            action = f'<a class="button plain" href="/bookings/{item.id}/cancel">Cancel</a>'
        else:
            action = ""
        cards += f"""<div class="card trip">{describe(trip, now)}
<span class="price">{pounds(item.price)}</span>{action}</div>"""
    return page("My bookings", cards)


def cancel_page(db, now, item):
    trip = store.get_trip(db, item.trip_id)
    policy = (PAGES / "cancellation.html").read_text(encoding="utf-8")
    refund = pounds(cancellation.refund_amount(trip, item.price, now))
    body = f"""<div class="card trip">{describe(trip, now)}
<span class="price">{pounds(item.price)}</span></div>
<div class="card policy">{policy}</div>
<div class="card refund">If you cancel now, you get back <span class="price">{refund}</span>
of the {pounds(item.price)} you paid.</div>
<form class="row" method="post"><button class="button">Cancel this booking</button>
<a class="button plain" href="/bookings">Keep it</a></form>"""
    return page("Cancel booking", body)


def payouts_page(db):
    rows = ""
    for item in store.all_bookings(db):
        trip = store.get_trip(db, item.trip_id)
        rows += f"""<tr><td>{OPERATORS[trip.operator_id].name}</td>
<td>{escape(trip.origin)} to {escape(trip.destination)}</td><td>{item.status}</td>
<td class="money">{pounds(item.refund)}</td>
<td class="money">{pounds(payouts.operator_share(trip, item))}</td></tr>"""
    return page(
        "Operator payouts",
        f"""<div class="card"><table><tr><th>Operator</th><th>Trip</th><th>Booking</th>
<th class="money">Passenger refund</th><th class="money">We owe the operator</th></tr>
{rows}</table></div>""",
    )


class Handler(BaseHTTPRequestHandler):
    db = None

    def log_message(self, *args):
        pass

    def reply(self, body, kind="text/html", status=200):
        body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def not_found(self):
        self.reply(page("Page not found", '<a href="/">See all trips</a>'), status=404)

    def find_booking(self, path):
        """The booking in /bookings/<number>/cancel, if it can still be cancelled."""
        match = re.fullmatch(r"/bookings/(\d{1,9})/cancel", path)
        item = store.get_booking(self.db, int(match[1])) if match else None
        if item and item.status == "paid":
            if store.get_trip(self.db, item.trip_id).departs_at > datetime.now(timezone.utc):
                return item
        return None

    def do_GET(self):
        url, now = urlsplit(self.path), datetime.now(timezone.utc)
        query = parse_qs(url.query)
        if url.path == "/":
            search = (query.get(name, [""])[0] for name in ("from", "to"))
            self.reply(trips_page(self.db, now, *search))
        elif url.path == "/bookings":
            self.reply(bookings_page(self.db, now))
        elif url.path == "/payouts":
            self.reply(payouts_page(self.db))
        elif url.path == "/finance/bookings.json":
            self.reply(json.dumps(finance_api.bookings(self.db)), "application/json")
        elif url.path == "/style.css":
            self.reply((PAGES / "style.css").read_text(encoding="utf-8"), "text/css")
        elif item := self.find_booking(url.path):
            self.reply(cancel_page(self.db, now, item))
        else:
            self.not_found()

    def do_POST(self):
        path, now = urlsplit(self.path).path, datetime.now(timezone.utc)
        if item := self.find_booking(path):
            cancellation.cancel(self.db, item, now)
        elif match := re.fullmatch(r"/trips/(\d{1,9})/book", path):
            trip = store.get_trip(self.db, int(match[1]))
            if not trip or trip.departs_at <= now:
                return self.not_found()
            try:
                held = booking.hold_seat(
                    self.db, trip, demo_data.PASSENGER, demo_data.PHONE, now
                )
            except booking.SoldOut:
                return self.reply(page("Sorry, this trip is full", ""), status=409)
            payments.charge(payments.demo_gateway, trip.price)
            booking.confirm(self.db, held, datetime.now(timezone.utc))
        else:
            return self.not_found()
        self.send_response(303)
        self.send_header("Location", "/bookings")
        self.end_headers()


def serve(db, port=PORT):
    Handler.db = db
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"RideLine is at http://127.0.0.1:{port} (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

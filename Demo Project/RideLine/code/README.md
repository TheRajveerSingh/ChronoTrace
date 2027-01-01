# RideLine

Bus tickets between cities. Passengers book a seat on coaches run by our partner operators.

Needs Python 3.11 or newer and nothing else.

```
python -m unittest        # run the tests
python -m rideline        # open http://127.0.0.1:8800
```

The website starts with made-up trips and bookings every time, so you can click anything.

| File | What it does |
|---|---|
| `rideline/trips.py` | Finds trips |
| `rideline/booking.py` | Holds and sells seats |
| `rideline/payments.py` | Charges cards |
| `rideline/cancellation.py` | Cancels bookings and works out refunds |
| `rideline/payouts.py` | Works out what we owe each operator |
| `rideline/web.py` | The website |
| `docs/adr` | Technical decisions |

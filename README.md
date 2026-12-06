# ParkingLagbe? (Smart Parking Management System)

CSE471 Group 02. FastAPI + SQLAlchemy + **XAMPP MySQL (MariaDB)**, HTML/Tailwind/JS frontend. No SQLite.

## Run it on XAMPP (only an SQL import, no migrations needed)

1. Open the **XAMPP Control Panel** and start **Apache** and **MySQL**.
2. Go to <http://localhost/phpmyadmin> -> **Import** -> choose `parkinglagbe.sql` -> **Go**.
   (It creates the database `parkinglagbe`, all tables and demo data. Importing again resets everything.)
3. Double-click **`run_windows.bat`** (creates `.venv`, installs packages, starts the server, opens the browser).
   Or by hand: `python -m venv .venv`, activate it, `pip install -r requirements.txt`, `uvicorn app.main:app --reload`.
4. Open <http://127.0.0.1:8000>.

`.env` is already set for XAMPP (user `root`, empty password, port 3306, database `parkinglagbe`).
If your XAMPP MySQL root has a password, edit `DATABASE_URL` in `.env` (`root:YOURPASS@localhost`).

Logins: host `host@parkinglagbe.com` / `Host@1234`, attendant `attendant@parkinglagbe.com` / `Attendant@1234`,
driver `driver@parkinglagbe.com` / `Driver@1234`, other driver `other.driver@parkinglagbe.com` / `Driver@1234`.
New drivers: **Create a driver account** (password 10+ chars).

All demo bookings in `parkinglagbe.sql` are dated relative to the moment you import (`NOW()`), so you always have
upcoming bookings (inside / outside the refund period, pending, already started, cancelled) plus 5 months of history.

| Page | Who | Feature |
|---|---|---|
| `/` | all | Home, links for your role, **Log out** |
| `/auth.html` | all | **Sign in / Create a driver account** |
| `/members/member_2/host-slots.html` | host | Parking slot administration & type restrictions |
| `/members/member_3/availability.html` | driver | Live availability + book a slot |
| `/members/member_3/booking-conflict.html` | driver | Conflict timeline + alternative slots (opens by itself on a 409) |
| `/members/member_2/auto-assign.html` | driver | Auto-assign the nearest slot |
| `/my-bookings` | driver | **Booking Modification & Cancellation** (change time, cancel, refund, pay) |
| `/history` | driver | **Vehicle Parking History** (timeline, filters, spending, CSV) |

Logins: host `host@parkinglagbe.com` / `Host@1234`, driver `driver@parkinglagbe.com` / `Driver@1234`
(other seeded driver: `other.driver@parkinglagbe.com`). New drivers: **Create a driver account** (password 10+ chars).

Quick checks: `python -m pytest tests -q` and `PYTHONPATH=. python scripts/e2e_check.py` (the e2e script adds test rows; re-import the SQL afterwards).

### How the pieces fit together
- **One login.** `POST /api/auth/login` (form) and `POST /api/v1/auth/login` (JSON) both return a JWT *and* set the
  `parkinglagbe_session` cookie; the API accepts either (`core/deps.py`). Logging in on any page logs you in everywhere.
- **One schema.** The teammates' separate tables (`parking_areas`, `booking_owners`, `auth_sessions`, text plates) are
  replaced by the shared ones: an *area* is derived from `slots.area`; a booking belongs to a `vehicles` row; a plate typed
  on the booking form is registered as the driver's vehicle automatically (so it shows up in Parking History).
- **One booking rule set** in `services/booking_core.py`: vehicle/slot type restrictions, price = rate x hours - voucher,
  overlap check (`new.start < old.end AND new.end > old.start`, cancelled bookings never block), alternatives.
- **Slot types** are now Car / Bike / Electric / Handicap (old `Standard` slots become Car via migration `0002`).
- **Times** are stored as server-local wall-clock time; the browser's ISO times are converted (`core/timeutil.py`).
- **Pre-payment is a demo.** A new booking is *Pending* with a pending payment; **Pay** on My Bookings marks it paid and
  *Confirmed*. The Payments teammate replaces `booking_core.pay_booking` with the SSLCommerz callback.

## Structure

```
app/
  main.py          FastAPI app, includes every router
  core/            config (settings from .env), database, security (password hashing)
  models/          SQLAlchemy models (one file per entity)
  schemas/         Pydantic request/response schemas
  routers/         one router per module (auth, vehicles, slots, bookings, entry_exit, payments, analytics)
  templates/       HTML pages
  static/          css, js
alembic/           database migrations
seed.py            demo data
```

## Tables

users, gates, rates, system_settings, vehicles, slots, vouchers, bookings, parking_sessions, violations, payments, invoices

## Vehicle Parking History module

Driver opens a registered vehicle and sees one timeline of bookings, fines (with status) and payments, filterable by date range, with slot, duration, amounts and a monthly spending summary. No new tables (reads bookings, parking_sessions, violations, payments, slots).

```bash
python seed.py && python seed_history.py     # demo past data
uvicorn app.main:app --reload                # then open http://127.0.0.1:8000/history
```

Files: `routers/history.py` (API), `services/history_service.py` (logic), `schemas/history.py`, `templates/history.html`, `static/js/history.js`, `core/deps.py` (JWT current-user), `seed_history.py`. API: `GET /api/history/vehicles`, `GET /api/history/vehicles/{id}?date_from&date_to&kind&limit&offset`, `GET /api/history/vehicles/{id}/export.csv`.

## Booking Modification & Cancellation module

Driver sees upcoming bookings, changes date/time (same slot-conflict check as a new booking), or cancels. Cancelling inside the refund period (`refund_period_minutes` in system_settings, counted from booking creation) refunds the pre-paid amount, later = no refund. A cancelled booking frees the slot immediately. Only bookings that have not started can be changed. No new tables.

```bash
python seed.py && python seed_bookings.py    # demo bookings in different situations
uvicorn app.main:app --reload                # then open http://127.0.0.1:8000/my-bookings
```

Files: `routers/booking_manage.py` (API, prefix `/api/my-bookings`), `services/booking_manage_service.py`, `schemas/booking_manage.py`, `templates/my_bookings.html`, `static/js/my_bookings.js`, `seed_bookings.py`. (`routers/bookings.py` is untouched.)

## Team rules

- One branch per feature (`feature/<module>-<name>`), merge to `main` through a pull request.
- Only edit your own router/model files. Shared files (`core/`, `main.py`, `models/__init__.py`) change only after telling the group.
- Never commit `.env`.

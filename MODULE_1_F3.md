# Abrar Zaheen (22301170): Feature Implementation Notes

This document explains the implementation approach and current status of the
features assigned to Abrar Zaheen (22301170):

1. Module 1, Feature 3: Real-Time Availability Dashboard & Slot Filters.
2. Module 2, Feature 3: Booking Conflict Detection.

## Current status

| Feature | Status | Notes |
| --- | --- | --- |
| Module 1, Feature 3 | Implemented in the current code | Dashboard API, filters, area counts, five-second HTTP refresh, and static UI are present. |
| Module 2, Feature 3 | Implemented | Create and update endpoints check overlaps, allow back-to-back windows, and return same-area/type alternatives on conflict. |

The dashboard booking form creates pending bookings and reports conflicts with
alternative slots. Payment confirmation and account authentication are outside
this feature.

## Technology and database approach

- Backend API: FastAPI.
- Frontend: static HTML, CSS, and JavaScript.
- Database: MySQL.
- Database access: `mysql.connector` with direct SQL statements.
- Request and response validation: Pydantic models.

The backend uses the MySQL Connector directly instead of SQLAlchemy. Each
request opens a MySQL connection, executes parameterized SQL, and closes the
connection. Parameter placeholders (`%s`) are used for input values. This keeps
the SQL visible and follows the approach Abrar has used in earlier projects.

SQLAlchemy models and sessions are not used. The app creates its tables with
`CREATE TABLE IF NOT EXISTS` statements in `backend/app/database.py`; no
migration tool is currently configured. The MySQL database itself must exist
before starting the app. Local SQLite fallback is not supported.

## Backend file structure

- `backend/app/main.py` is the core: it creates the FastAPI app and registers
  each member's router.
- `backend/app/database.py` contains shared MySQL connection and table setup.
- `backend/app/members/member_3.py` contains Abrar's availability and booking
  conflict routes, SQL, and request/response schemas.
- Other members can add `member_1.py`, `member_2.py`, or `member_4.py` when
  their feature code is ready, then register its router in `main.py`.

This keeps each member's routes and SQL in their own file while sharing one
database connection function and one core app. SQL remains parameterized and
written directly with `mysql.connector`.

### Feature ownership

| Member | Assigned features | Router file |
| --- | --- | --- |
| 1 (23201263) | Vehicle registration; slot pre-booking | `members/member_1.py` when implemented |
| 2 (23201567) | Slot administration; nearest-slot assignment | `members/member_2.py` when implemented |
| 3 (22301170) | Live availability; booking conflict detection | `members/member_3.py` |
| 4 (23201568) | Vehicle parking history; booking modification/cancellation | `members/member_4.py` when implemented |

## Module 1, Feature 3: Availability dashboard

The dashboard snapshot includes:

- Total bookable, vacant, occupied, and maintenance slot counts.
- Area cards with live vacancy, occupancy, and a percentage bar.
- Slots grouped by floor in the frontend, with vacant, occupied, and
  maintenance states.
- Filters for floor, slot type (`Car`, `Bike`, `Electric`, `Handicap`), and
  parking area.
- The coordinates stored on parking areas, available for the later host map.

Maintenance slots are shown but excluded from bookable, vacant, and occupied
counts. A slot is considered occupied if it has an open parking session or a
pending/confirmed booking that includes the current time. Cancelled, future,
and expired bookings do not make a slot currently occupied.

### Refresh behavior

The frontend requests the REST snapshot when it opens and every five seconds
after that. Changing a filter immediately requests a new filtered snapshot.
This uses ordinary HTTP requests and does not require WebSockets or an event
bus. A change made by another module appears on the next poll, within about five
seconds.

## Module 2, Feature 3: Booking conflict detection

The booking workflow must reject overlapping active bookings for the same slot
while allowing bookings that touch at an endpoint. For a requested interval
`[start, end)`, an existing interval conflicts when:

```text
existing.start_at < requested.end_at
AND existing.end_at > requested.start_at
```

The API ignores cancelled bookings and excludes the booking being modified
during an update. A conflict returns HTTP 409 with a clear message and active
alternatives of the same slot type that are free for the full window, with the
requested area listed first when it has alternatives. Both create and update use this rule. The slot row is locked while a
booking is checked and written, preventing concurrent requests from both
claiming the same slot and time.

New bookings start in `pending` status. The dashboard form uses the selected
slot, vehicle plate, start time, and end time. If a conflict occurs, the driver
can select an alternative and submit the same time window again.

## API currently implemented

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Service health check. |
| GET | `/api/v1/availability/dashboard` | Return summary, areas, slots, and filter options. |
| POST | `/api/v1/bookings` | Create a pending booking, or return HTTP 409 with available alternatives. |
| PUT | `/api/v1/bookings/{booking_id}` | Change a future booking's time after the same conflict check. |

Dashboard query parameters are `floor`, `type`, and `area_id`. For example:

```text
/api/v1/availability/dashboard?floor=G&type=Electric&area_id=1
```

Booking creation accepts `slot_id`, `vehicle_plate`, `start_at`, and `end_at` as
JSON. Send timestamps in ISO 8601 format. Back-to-back booking windows are
accepted; overlapping pending or confirmed bookings are rejected.

## Local setup

From `parkinglagbe/backend`:

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create `backend/.env` with `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, and
`DB_NAME`. Create the MySQL database matching `DB_NAME`. Do not commit `.env`
or real database credentials. Start the API (the app creates its tables on
startup):

```powershell
python -m app.main
```

The local MySQL database currently contains 4 areas, 120 slots, 55 bookings,
and 28 parking sessions copied from the old sample database. On a fresh setup,
the app creates empty tables and inserts no sample rows.

Serve the static frontend from `parkinglagbe/frontend` with any static file
server. The default API URL is `http://127.0.0.1:8000`; it can be overridden
with `?api=https://your-api` or `window.PARKINGLAGBE_API_BASE` before `app.js`
loads.

## Files

- `backend/app/main.py`: core FastAPI app and router registration.
- `backend/app/database.py`: shared MySQL connection and table setup.
- `backend/app/members/member_3.py`: availability and booking conflict features.
- `backend/requirements.txt`: FastAPI, MySQL Connector, dotenv, and Uvicorn.
- `frontend/index.html`, `frontend/styles.css`, `frontend/app.js`: dashboard UI.

## Implementation boundaries

- Authentication and role-based access are not implemented here.
- Payment processing and confirmation of pending bookings are not implemented
  here.
- The update API is available; the dashboard currently exposes booking
  creation and conflict alternatives.
- Entry/exit logging and overstay detection belong to other assigned features.
- Revenue analytics and geocoding belong to other assigned features.
- Dashboard data may be up to five seconds old because clients poll on a timer.

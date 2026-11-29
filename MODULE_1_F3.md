# Module 1 F3 — Real-Time Availability Dashboard & Slot Filters

Implemented by Abrar Zaheen (22301170). Full stack: FastAPI backend + static
HTML/CSS/JS frontend aligned with the team's Figma **Availability Dashboard**
frame.

## What is implemented

- Live counts for **bookable / vacant / occupied / maintenance** slots.
- **Area cards** with live vacancy, occupancy bar and bookable-slot count.
- **Slot map** grouped by floor with vacant/occupied/maintenance states.
- **Filters** by floor (`G`, `1`, `2`, …), slot type (`Car`, `Bike`, `Electric`,
  `Handicap`) and area. Filters apply to the summary, area cards and slot map.
- **Auto-refresh**: WebSocket push on connect, on change events, and every
  5 seconds; HTTP polling fallback when the socket is offline.
- Maintenance slots are excluded from bookable/vacant/occupied counts.
- A slot is **occupied** when it has an open parking session *or* a
  pending/confirmed booking covering the current instant. Back-to-back and
  future/past/cancelled bookings do not occupy the slot.

## Run locally

```bash
cd parkinglagbe/backend
python -m venv venv
venv\Scripts\activate            # or: source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env           # MySQL in production; SQLite works locally if omitted
py -3 -m app.main --seed --force # demo data matching the Figma numbers
py -3 -m app.main                # start the API on http://127.0.0.1:8000
```

Serve the dashboard from `parkinglagbe/frontend` (any static server):

```bash
cd parkinglagbe/frontend
python -m http.server 5500
# open http://127.0.0.1:5500/  (API defaults to http://127.0.0.1:8000)
```

Override the API origin with `?api=https://your-api` or
`window.PARKINGLAGBE_API_BASE` before `app.js` loads.

Tests: `cd backend && python -m pytest -q`.

## API

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/v1/availability/dashboard` | Full snapshot: summary, areas, filtered slots, floor groups, filter options, `version`, `last_changed_at` |
| GET | `/api/v1/availability/slots` | Filtered slot list only |
| GET | `/api/v1/availability/areas` | Area summaries only |
| POST | `/api/v1/availability/notify` | Change hook for other modules (`{"reason": "vehicle-exit"}`) |
| WS | `/api/v1/availability/ws` | Live snapshot on connect, on events, and every 5s |
| GET | `/health` | Health check |

Query parameters (REST and WS): `floor`, `type`, `area_id`. Example:
`GET /api/v1/availability/dashboard?floor=G&type=Electric&area_id=1`.

## Integration for Modules 2 / 3 / 4

After committing a booking, entry, exit or slot-status change, publish an event
so every dashboard client refreshes immediately:

```python
from app.main import availability_events

await availability_events.publish("booking-created")   # or vehicle-entry / vehicle-exit
```

Or call `POST /api/v1/availability/notify` from another service. No client
needs to know which record changed — each WebSocket subscriber recomputes its
own filtered snapshot. `ParkingArea.latitude` / `longitude` are already present
for the Module 4 Nominatim map markers.

## Files

- `backend/app/main.py` — everything: DB, tables, schemas, counts/filters,
  event bus, REST + WebSocket routes and the seed command
- `backend/tests/test_availability.py` — one file with fixtures and all tests
- `frontend/` — dashboard UI (Figma tokens: `#f2f2ec`, `#14281f`, `#1f7a4d`, `#d9ff5a`)

## Out of scope (owned by other members)

Authentication/roles, booking creation and conflict detection (Module 2),
entry/exit logging and overstay jobs (Module 3), revenue analytics and
geocoding (Module 4). The booking button is a UI hook only.

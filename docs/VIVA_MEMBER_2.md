# Viva Notes: Humaira Fairuj (23201567), Member 2

**Project:** ParkingLagbe? (Smart Parking Management System). CSE471, Group 02, Section 09, Fall 2026.
**My features:**
- **Module 1, Feature 2:** Parking Slot Administration & Type Restrictions (Host)
- **Module 2, Feature 2:** Auto-Assignment of Nearest Slot (Driver)

**Branch:** `humaira`.
**My code:**
- `backend/app/members/member_2.py`: all my backend code
- `frontend/members/member_2/`: my pages (`host-slots.*`, `auto-assign.*`)
- `backend/tests/test_member_2.py`: unit tests

---

## Everything I have done so far (summary)

| # | Work | Files | Status |
|---|---|---|---|
| 1 | Moved my branch onto the team's shared layout (member modules, direct MySQL, cookie login) by fast-forwarding to `migration/backend-structure` | — | Done |
| 2 | **Module 1 F2: Parking Slot Administration** (host API + host panel page) | `member_2.py`, `host-slots.html/.css/.js` | Done, tested |
| 3 | **Module 2 F2: Auto-Assignment of Nearest Slot** (driver API + page) | `member_2.py`, `auto-assign.html/.css/.js` | Done, tested |
| 4 | Database: added `road_no`, `building_name` to `slots` safely at startup | `ensure_member_2_schema()` | Done |
| 5 | Unit tests (16) + end-to-end API test against real MySQL (30 checks) + browser test | `backend/tests/test_member_2.py` | All pass |
| 6 | Wired my routes into the app, seeded a demo host account, added dashboard links | `main.py`, `seed.py`, `dashboard.js` | Done |
| 7 | **Bug fix (shared):** `/auth/logout` crashed the server on every logout (returned a response with no status code) | `common_auth.py` | Fixed |
| 8 | One-command local run scripts (venv, packages, `.env`, MySQL check/start, DB create, seed, start server) | `run-local.ps1`, `run-local.sh` | Done, tested |
| 9 | Project README: setup, options, demo accounts, pages, API list, structure, team table, troubleshooting | `README.md` | Done |
| 10 | Redesigned the **Sign in / Create account** page (see §11) | `auth.html`, `auth.css`, `auth.js` | Done, tested |
| 11 | These viva notes | `docs/VIVA_MEMBER_2.md` | — |

Commits on `humaira`: `10d9a63` (features + tests + logout fix), `9d7e3bb` (README + run scripts), `6229bc0` (sign-in page + viva notes).

---

## 0. 30-second pitch (say this first)

> **Feature 1 (slot admin):** A host can register, view, edit and delete parking slots. Each slot has an
> auto-generated Slot ID, an area, road and building, a floor, a type (Car, Bike, Electric, Handicap) and a status.
> A slot can be put in **maintenance mode**. It is then excluded from booking and from the live availability counts
> until it is reactivated. A slot with booking history can't be deleted, so history is never lost.
>
> **Feature 2 (auto-assign):** A driver doesn't pick a slot by hand. They pick a preferred area, their vehicle type
> and a time window. The system finds every slot of the right type that is free for the *whole* window and ranks
> them. Slots in the preferred area come first, then nearest by distance, then lowest floor. If the preferred area
> is full, it falls back to the next nearest slot in another area. The booking is created as *Pending*, and the slot
> row is locked so two drivers can never get the same slot.

---

## 1. Requirement → what I built (checklist)

### Module 1 Feature 2: Parking Slot Administration & Type Restrictions

| Requirement (from the doc) | How it is done | Where |
|---|---|---|
| Host registers slots with **Slot ID** | Auto-generated: first letter of the area + running number from 101 (`D-101`, `D-102`, `G-201`…). It never changes on edit. | `next_slot_code()`, `create_slot()` |
| …**street/area** | Area is free text. An existing area is reused case-insensitively, otherwise a new `parking_areas` row is created. Road no. and house/building are stored too. | `_get_or_create_area()` |
| …**floor** | Validated: letters, digits or `-`, max 10 chars (`G`, `2`, `B2`), stored in upper case. | `SlotIn._floor()` |
| …**type** | Enum `Car / Bike / Electric / Handicap`. Anything else is rejected with 422. | `SlotType` (shared with member 3) |
| …**status** | `active` or `maintenance` | `SlotStatus` |
| Host can **edit, view, delete** | `PUT`, `GET`, `DELETE /api/v1/host/slots/{id}` | `update_slot`, `get_slot`, `delete_slot` |
| **Maintenance mode** excludes the slot from **booking** | Every booking path only accepts slots with `status='active'` (`lock_bookable_slot`, and my `_free_candidates`). | member_3 `lock_bookable_slot()`, my `_free_candidates()` |
| …and from **availability counts** | The live dashboard counts maintenance slots separately, not as bookable/vacant. | member_3 `build_dashboard()` |
| …**until reactivated** | `PATCH /{id}/status` with `{"status":"active"}` makes it bookable again instantly. | `set_status()` |
| Only hosts can do this | Every route has `require_roles("host")`. Drivers get **403**, and anyone not logged in gets **401**. | `CurrentHost` |
| Extra: protect history | A slot with any booking or parking session **cannot be deleted** (409). The host is told to use maintenance mode instead. | `delete_slot()` |
| Extra: warn the host | The edit form shows how many upcoming bookings a slot has before you put it in maintenance. | `_upcoming_counts()` |
| Extra: list page | Summary cards (total / active / maintenance), search by Slot ID, filters by area, floor, type and status. | `list_slots()` |

### Module 2 Feature 2: Auto-Assignment of Nearest Slot

| Requirement (from the doc) | How it is done | Where |
|---|---|---|
| Driver picks a **preferred area** instead of a slot | `GET /auto-assign/areas` fills a dropdown. The request sends `area_id`. | `assign_areas()` |
| System **automatically assigns** a slot | `POST /auto-assign/preview` shows it, `POST /auto-assign/book` books it. | `assign_preview()`, `assign_and_book()` |
| **Nearest available** | Candidates are ranked by distance (Haversine) and floor. | `rank_candidates()` |
| Slot **matches the vehicle type** | SQL filter `slot_type = vehicle_type` | `_free_candidates()` |
| …for the **requested time window** | Excludes slots with an overlapping pending/confirmed booking **or** an overlapping parking session (vehicle physically inside). | `_free_candidates()` |
| Proximity by **vehicle-to-slot distance** | Distance from the driver's GPS location (browser geolocation), or from the preferred area's coordinates if the driver doesn't share location | `haversine_km()`, `_ranked_for()` |
| …and **floor number** | Tie-breaker: fewer levels from the ground is better (`G`=0, `1`=1, `B2`=2) | `floor_level()` |
| **Fallback** to next nearest when preferred is full | If no free slot is in the preferred area, the nearest slot in another area is used. The response has `fallback: true` and a message. | `rank_candidates()`, `_message()` |
| Booking is safe under concurrency | Each candidate's row is locked with `SELECT … FOR UPDATE` and the overlap is re-checked before insert. If taken, it tries the next candidate. | `assign_and_book()` |
| Only drivers | `CurrentDriver` dependency (hosts get **403**) | `common_auth.require_roles("driver")` |

---

## 2. How the system fits together

```
Browser (HTML/CSS/JS)                 FastAPI backend                       MySQL
---------------------                 ---------------                       -----
host-slots.html  --fetch + cookie-->  /api/v1/host/slots/*   (member_2) --> parking_areas, slots,
auto-assign.html --fetch + cookie-->  /api/v1/auto-assign/*  (member_2) --> bookings, booking_owners,
                                      /api/v1/auth/*         (common)   --> users, auth_sessions
                                      /api/v1/availability/* (member_3) --> parking_sessions
```

- **Backend:** Python **FastAPI**. Pydantic models validate input, and SQL is run directly with `mysql-connector-python` using **parameterised queries** (`%s`), so there is no SQL injection.
- **Auth:** login sets an **HttpOnly session cookie**. The server stores only the **SHA-256 hash** of the token in `auth_sessions`. `require_roles("host")` / `require_roles("driver")` check the role on every request.
- **Frontend:** plain HTML/CSS/JS. All requests go through `frontend/core/api.js` (`ParkingLagbeAPI.request`, with credentials included). Every value put into the page goes through `esc()`, so there is no XSS.
- **Startup:** `main.py` → `init_db()` creates the tables, then my `ensure_member_2_schema()` adds `slots.road_no` and `slots.building_name` if they are missing. It is idempotent, so it is safe on every start.

### Tables I use

| Table | Columns that matter for me |
|---|---|
| `parking_areas` | `id, name (UNIQUE), address, latitude, longitude, is_active` |
| `slots` | `id, code (UNIQUE), area_id → parking_areas, floor, slot_type, status, road_no*, building_name*` (*added by me) |
| `bookings` | `slot_id, vehicle_plate, start_at, end_at, status (pending/confirmed/cancelled)` |
| `booking_owners` | `booking_id → user_id` (which driver owns a booking) |
| `parking_sessions` | `slot_id, entry_at, exit_at` (a vehicle physically in the slot) |

---

## 3. Module 1 Feature 2 in detail

### API

| Method | Path | Body / query | Result |
|---|---|---|---|
| GET | `/api/v1/host/slots` | `?q=&area_id=&floor=&type=&status=` | `{summary, items[], options}` |
| POST | `/api/v1/host/slots` | `{area, floor, type, status, road_no, building_name}` | 201 + slot |
| GET | `/api/v1/host/slots/{id}` | — | slot (+ `upcoming_bookings`) |
| PUT | `/api/v1/host/slots/{id}` | same as POST | updated slot (code unchanged) |
| PATCH | `/api/v1/host/slots/{id}/status` | `{"status": "maintenance"}` | updated slot |
| DELETE | `/api/v1/host/slots/{id}` | — | 204, or **409** if it has history |

Example create:

```json
POST /api/v1/host/slots
{ "area": "Dhanmondi", "floor": "b1", "type": "Car", "road_no": "06", "building_name": "Shubastu" }

201 → { "id": 6, "code": "D-104", "area": "Dhanmondi", "floor": "B1", "type": "Car",
        "type_code": "CAR", "status": "active",
        "address_label": "Dhanmondi · Road 06 · Shubastu", "upcoming_bookings": 0, ... }
```

### Slot ID generation (`next_slot_code`)
1. Take the first English letter of the area name (`Dhanmondi` → `D`). If there is none, use `S`.
2. Find all existing codes like `D-<number>` and take the highest number. If there are none, start from 100.
3. New code = highest + 1, so `D-101`, `D-102`, …
4. **Race condition:** two hosts could generate the same code at the same moment. The `code` column is **UNIQUE**, so the second insert fails with MySQL error **1062**. I catch that, roll back and **retry up to 3 times**.

### Maintenance mode: why it works everywhere
I don't need special code in every feature. Every place that books or counts slots already filters on `status = 'active'`:
- Booking (member 3) → `lock_bookable_slot()` → `WHERE s.status = 'active'`. A maintenance slot gives 404 "Active parking slot not found".
- Auto-assign (mine) → `_free_candidates()` → `AND s.status = 'active'`.
- Live dashboard (member 3) → counts a maintenance slot under `maintenance`, not `bookable/vacant`.

Existing upcoming bookings are **not auto-cancelled**. The host sees a warning with the count, because cancelling and refunds belong to Module 2 F4.

### Why delete is blocked
If a slot that has bookings or parking sessions were deleted, the driver's parking history (M1 F4), fines and invoices would lose their slot. So `DELETE` returns **409**: "This slot has booking or parking history and cannot be deleted. Put it in maintenance mode instead."

---

## 4. Module 2 Feature 2 in detail

### API

| Method | Path | Body | Result |
|---|---|---|---|
| GET | `/api/v1/auto-assign/areas` | — | active areas + count of active slots per type |
| POST | `/api/v1/auto-assign/preview` | `{area_id, vehicle_type, start_at, end_at, latitude?, longitude?}` | `{slot, fallback, message, alternatives[≤5]}`, no database write |
| POST | `/api/v1/auto-assign/book` | same + `vehicle_plate` | 201 `{id, slot, fallback, message, status: "pending", ...}` |

Errors: **422** for a bad window (start in the past, or end ≤ start), **404** if the preferred area is not found, **409** if no free slot of that type exists in any area.

### The algorithm, step by step
1. **Validate the window:** the start must be in the future and the end after the start. Times are converted to **UTC** before saving (`normalize_datetime`).
2. **Find candidates** (`_free_candidates`, one SQL query). A slot is a candidate when:
   - `slot_type = vehicle_type`
   - `status = 'active'` and its area `is_active = 1`
   - **no booking** with status pending/confirmed overlaps the window
   - **no parking session** overlaps the window (a vehicle that hasn't left counts as occupied)
3. **Pick the origin point:** the driver's GPS coordinates if shared, otherwise the preferred area's coordinates.
4. **Rank** (`rank_candidates`) by this sort key, compared left to right:
   ```
   ( not in preferred area,     # preferred area first (False < True)
     has no coordinates,        # slots we can't measure go last
     distance_km,               # Haversine distance from the origin
     floor_level,               # fewer levels from ground first
     code )                     # stable tie-break: D-101 before D-102
   ```
5. **Preview** returns the first one plus up to 5 alternatives. If its area isn't the preferred one → `fallback = true`, with the message "Dhanmondi has no free slot… Assigned the next nearest slot G-201 in Gulshan."
6. **Book:** go through the ranked list. For each candidate, `SELECT … FOR UPDATE` locks the slot row and the overlap check runs again. The first one that is still free gets the `INSERT` with status `pending`, plus a row in `booking_owners`. Then commit. If all were taken → 409.

### Overlap rule (the same rule member 3 uses)
Two bookings overlap when **`existing.start < new.end AND existing.end > new.start`**.
- 2:00–4:00 vs 3:00–5:00 → `2 < 5` and `4 > 3` → **overlap** (blocked).
- 2:00–4:00 vs 4:00–6:00 → `4 > 4` is false → **no overlap**, so back-to-back is allowed.

These are *half-open* intervals `[start, end)`.

### Haversine distance (`haversine_km`)
Straight-line distance over the Earth's surface between two lat/lng points:
```
a = sin²(Δφ/2) + cos φ1 · cos φ2 · sin²(Δλ/2)
d = 2R · asin(√a),   R = 6371 km
```
Example: Dhanmondi (23.7461, 90.3742) to Gulshan (23.7925, 90.4078) is about 6.2 km.

### Floor level (`floor_level`)
"How many levels you must drive from the ground": `G`/`0` → 0, `1` → 1, `3` → 3, `B1` → 1, `B2` → 2, `LG1` → 1, unknown → 99 (last).

### Why preview and book are separate
Preview lets the driver see which slot they'll get (and whether it's a fallback) before committing. Book runs the whole search again under row locks. Between preview and book another driver might have taken that slot, and then the next best slot is given. The response always says which slot was really booked.

### Why the booking is "Pending"
The requirement says a booking is Pending until pre-payment is verified (Module 2 F1, Module 4 F4). Auto-assign only creates the reservation.

---

## 5. Frontend pages

### Host: `frontend/members/member_2/host-slots.html`
- On load it calls `/api/v1/auth/me`. Not logged in → sent to the login page. Not a host → sent home.
- Hash routing in one page: `#/` list, `#/new` add, `#/view/<id>`, `#/edit/<id>`.
- **List:** 3 summary cards, search box (debounced 300 ms), area/floor dropdowns, type chips and a Maintenance chip, and View/Edit/Delete per row.
- **Form:** Slot ID shown as auto-generated (read-only), Floor, Area (with suggestions from existing areas), Road No., House/Building, type and status toggles. A live **preview card** on the right updates as you type. Shows a warning if you switch a slot with upcoming bookings to maintenance.
- Errors from the server (422 field errors, 409 messages) appear under the right field or as a toast.

### Driver: `frontend/members/member_2/auto-assign.html`
- Area dropdown (with active slot count), vehicle plate, vehicle type (Car/Bike/Electric/Handicap), date, start, end.
- **Use my location** button (browser geolocation; optional).
- An end time earlier than the start (e.g. 23:00 → 01:00) is treated as **ending the next day**.
- **Find nearest slot** → shows the assigned slot card, the fallback notice if any, and the next nearest alternatives.
- **Book this slot** → creates the booking and shows "Booking #N … Status: Pending".

---

## 6. Live demo script for the viva (about 5 minutes)

1. Start: `.\run-local.ps1 -StartMySql -Seed` → open http://127.0.0.1:8000
2. **Sign in as host** (`host@parkinglagbe.com` / `Host@12345`) → **Manage parking slots**.
3. Show the summary (5 total, 4 active, 1 maintenance) and filter by **Electric** and by **Gulshan**.
4. **Add New Slot:** Area `Dhanmondi`, Floor `1`, type Car → saved as **D-104** (auto ID). Show the preview card.
5. **Edit** D-104 → change the floor and show that the ID stays the same. Put it in **Maintenance**.
6. Log out → **sign up a driver** → **Auto-assign the nearest slot**.
7. Area Dhanmondi, Car, tomorrow 10:00–12:00 → **D-101** assigned (D-104 is in maintenance, so it is skipped).
8. **Book this slot** → Pending booking.
9. Same request again → Dhanmondi is now full for Car → **fallback to G-201 in Gulshan** (G-202 is in maintenance).
10. Request 12:00–13:00 → **D-101 again**, because back-to-back is allowed.
11. Change the type to **Bike** → "No free Bike slot" (409), which shows type matching. Add a Bike slot as host first if you want a success.
12. Log back in as host → try to **Delete D-101** (it now has a booking) → 409 "use maintenance mode instead". Delete an unused slot → it disappears.
13. Optional: open the **Live availability** page (member 3) and show the maintenance count changing when you toggle a slot.

---

## 7. Testing (what I can say I verified)

- **Unit tests** (`python -m pytest backend/tests -q`): **16 passed**.
  - Slot ID generation (`D-101`, increments, non-ASCII area → `S-101`)
  - Input cleaning and validation (floor format, unknown type rejected)
  - Haversine distance, floor levels
  - Ranking: preferred area first, lowest floor, fallback to the nearest other area, driver location changes the order, slots without coordinates go last
- **End-to-end API test against a real MySQL (XAMPP MariaDB):** **30 checks passed**, including:
  - 401 when logged out
  - 403 for the wrong role
  - CRUD, filters and the summary
  - auto ID and invalid floor → 422
  - maintenance reduces the dashboard's bookable count
  - preferred-area assignment and fallback
  - back-to-back allowed
  - no slot → 409
  - type matching
  - delete blocked → 409, unused delete → 204
- **Manual UI test** in the browser: host list/edit, driver preview → book (including a window crossing midnight).

---

## 8. Likely viva questions, with answers

**Q: Why is the Slot ID auto-generated instead of typed by the host?**
A: It avoids duplicates and typos, and the area letter makes IDs readable (`D-` = Dhanmondi). It never changes after creation, so bookings and history always point to the same ID.

**Q: What happens if two hosts add a slot at the same time?**
A: Both may compute `D-105`. The `code` column is UNIQUE, so one insert fails with MySQL error 1062. I catch it, roll back and retry (up to 3 times) with a fresh number.

**Q: How does maintenance mode remove a slot from booking without changing the booking code?**
A: All booking and availability queries already require `status = 'active'`. Changing the status is enough, and reactivating makes the slot available again immediately.

**Q: What happens to existing bookings when a slot goes into maintenance?**
A: They are not cancelled automatically. The host sees a warning with the number of upcoming bookings. Cancelling and refunds are Module 2 F4's responsibility.

**Q: Why can't a host delete any slot?**
A: Deleting a slot with history would break parking history, fines and invoices. Soft-disabling (maintenance) keeps the data consistent, so delete only works for unused slots.

**Q: How do you stop a driver from opening the host panel?**
A: On the server, every host route depends on `require_roles("host")`, which reads the session cookie and returns 403 for other roles. The page also redirects, but the server check is what really protects it.

**Q: How do you prevent SQL injection?**
A: Every query uses placeholders (`%s`) with parameters, never string concatenation of user input. Dynamic `WHERE` clauses only join fixed strings; values still go through parameters.

**Q: How do you prevent XSS?**
A: Every value inserted into HTML goes through `esc()`, which escapes `& < > " '`. Messages use `textContent`.

**Q: How is "nearest" calculated?**
A: With the Haversine great-circle distance between the driver (or the preferred area) and each slot's area coordinates, then floor level as the tie-breaker.

**Q: Why Haversine and not road distance?**
A: It needs no paid API and is accurate enough within a city to rank areas. A routing API (e.g. OSRM) could replace it later without changing the ranking logic.

**Q: What if the driver doesn't allow location?**
A: The preferred area's coordinates are used as the origin, so the preferred area is distance 0 and other areas are ranked by distance from it.

**Q: Explain the fallback.**
A: Slots in the preferred area always rank first. If none of them is free for the window and type, the first ranked slot is the nearest one in another area. The API marks it `fallback: true` with a clear message.

**Q: Explain the overlap condition.**
A: `existing.start < new.end AND existing.end > new.start`. It catches partial overlaps, containment and identical windows, but allows back-to-back bookings (4:00 end, 4:00 start).

**Q: Two drivers press "Book" at the same moment for the same slot. What happens?**
A: Booking runs in a transaction. `SELECT … FOR UPDATE` locks the slot row, so the second driver waits. When they continue, the overlap check sees the first booking and moves to the next candidate. Nobody is double-booked.

**Q: Why check parking sessions as well as bookings?**
A: A vehicle can still be inside (no exit yet, e.g. overstaying). Its session overlaps the window, so the slot is physically not free even without a booking.

**Q: Why is the vehicle type sent in the request?**
A: In the current shared layout bookings store `vehicle_plate`, but there is no vehicles table yet (that is Member 1's Module 1 F1). When it exists, the type can be read from the driver's registered vehicle.

**Q: How are time zones handled?**
A: The browser sends ISO times with a timezone. The server converts them to naive UTC for MySQL `DATETIME`, and responses add `+00:00` back, so the browser shows local time correctly.

**Q: How did you add `road_no` / `building_name` without breaking teammates' databases?**
A: `ensure_member_2_schema()` checks `information_schema.columns` and runs `ALTER TABLE … ADD COLUMN` only if a column is missing. It runs at startup and is safe to repeat.

**Q: Why Pydantic models?**
A: They validate and clean input before any SQL runs: type enums, lengths, floor regex, lat/lng ranges, gt=0 IDs. Errors come back as 422 with the field name, and the form shows them under the right input.

**Q: What HTTP status codes do you use and why?**
A:
- 200/201/204: success.
- 401: not logged in.
- 403: wrong role.
- 404: slot or area not found.
- 409: conflict (no free slot, slot has history, duplicate ID after retries).
- 422: invalid input.

---

## 9. Limitations and future work (good to admit honestly)

- **Map pin:** areas have lat/lng from seed data. Hosts can't yet drop a pin; areas created from the form have no coordinates and rank after measured ones. Module 4 F3 (Nominatim geocoding) can fill them in.
- **Distance granularity:** distance is per area (building), not per individual slot. Inside an area, floor level decides.
- **Vehicle type** comes from the form until the vehicles table (Member 1) is merged.
- **Fee breakdown and pre-payment** are Module 2 F1 / Module 4. Auto-assign creates the Pending reservation they confirm.
- **Electric vehicles** are matched only to Electric slots (strict type matching), as the requirement says "matches the vehicle type".

---

## 10. Code map (`backend/app/members/member_2.py`)

| Lines (approx.) | What |
|---|---|
| 62 | `ensure_member_2_schema()`: add road/building columns |
| 87–165 | Pure helpers: `clean_text`, `slot_code_letter`, `next_slot_code`, `address_label`, `haversine_km`, `floor_level`, `rank_candidates` |
| 171–237 | Pydantic models for slot admin (`SlotIn`, `SlotOut`, `SlotListResponse`, …) |
| 247–296 | DB helpers: `_upcoming_counts`, `_load`, `_get_or_create_area` |
| 298–455 | **M1 F2 routes:** list, get, create, update, set status, delete |
| 463–513 | Pydantic models for auto-assign (`AssignRequest`, `AssignPreview`, `AssignBooking`, …) |
| 515–580 | `_free_candidates` (SQL), `_ranked_for`, `_message`, `_no_slot_error` |
| 583–670 | **M2 F2 routes:** areas, preview, book (with `FOR UPDATE`) |

Things I reuse from teammates:
- `common_auth.require_roles` / `CurrentDriver` for login and roles.
- `member_3.lock_bookable_slot`, `find_booking_conflict`, `normalize_datetime`, `validate_booking_window`, `SlotType`, `SlotStatus`.
- `database.assign_booking_owner`.

Shared files I touched:
- `main.py`: registered my routers and the schema check.
- `seed.py`: demo host account, road/building data.
- `dashboard.js`: links for host and driver.
- `common_auth.py`: fixed a logout crash (it returned a response with no status code).
- `README.md` and `run-local.ps1/.sh`: local setup.
- `auth.html`, `auth.css`, `auth.js`: redesigned sign-in / create-account page.

---

## 11. Extra work: Sign in / Create account page redesign

Not one of my two features, but I improved it, so be ready to explain it.

**What changed** (`frontend/auth.html`, `auth.css`, `auth.js`):
- **Two-column layout:** a dark green brand panel on the left with the three main features, and the form on the right. On phones the panel is hidden, the form fills the screen, and there is no sideways scrolling.
- **Tabs:** a "Sign in / Create account" switch. The heading, subtitle, browser tab title and URL (`?mode=login` / `?mode=register`) all follow the tab.
- **Only one form is visible at a time,** and switching tabs **clears the other form** (typed values, errors, shown password), so no data carries across.
- **Register form:**
  - full name, then email and phone side by side
  - password with a **Show/Hide** button and a **strength bar**
  - a new **Confirm password** field (checked in the browser and not sent to the server)
- **Error messages:**
  - checked in the browser before sending, and shown under the field they belong to ("Enter a valid email address", "Passwords do not match")
  - FastAPI's 422 errors are matched to their fields too
  - other errors (e.g. 409 "An account with this email already exists") appear in a red box at the top
- **Small touches:** the button says "Creating account…" / "Signing in…" while waiting, keyboard focus is visible, and the labels are linked to the inputs for screen readers.
- **Cache-busting:** `auth.css?v=3` / `auth.js?v=3`, so browsers load the new version.

**Bug found while doing it:** the old CSS had `display: grid` on the forms, which overrode the HTML `hidden` attribute, so both forms showed at once. I fixed it with `.auth-page [hidden] { display: none !important; }`.

**Likely questions:**
- *Why check the form in the browser if the server checks it too?* The browser check gives instant feedback. The server check is the real security: users can bypass the browser.
- *Why isn't "confirm password" sent to the server?* It only guards against typos. The server needs just one password, which it hashes with bcrypt.
- *Why only drivers can register?* The requirement says host and attendant accounts are created by the host, so public sign-up creates drivers only.

---

## 12. Running the project (how I'll start it in the viva)

```powershell
.\run-local.ps1 -StartMySql -Seed
```
Then open http://127.0.0.1:8000. The script:
1. creates `venv/` and installs packages (only when `requirements.txt` changes)
2. creates `backend/.env` from the example if it's missing
3. checks MySQL, and with `-StartMySql` starts XAMPP's MySQL
4. creates the `parkinglagbe` database if needed
5. with `-Seed`, loads demo areas, slots and the demo host
6. starts the API with auto-reload

The backend also serves the frontend, so it's one URL for both. `-SeparateFrontend` serves the frontend on :5500 instead. Mac/Linux: `./run-local.sh --seed`.

**Demo logins:** host `host@parkinglagbe.com` / `Host@12345`. For a driver, sign up on the page (10+ character password).

---

## 13. Checklist before the viva

- [ ] Internet works (if `git` says "Could not resolve host", reconnect the Wi-Fi). It's only needed for `git pull`, not for the demo.
- [ ] Only one server on port 8000. If sign-in or register suddenly gives "Internal Server Error", an old server is probably still running: close it (Ctrl+C in its window, or `Stop-Process -Id <pid> -Force`) and start again.
- [ ] `.\run-local.ps1 -StartMySql -Seed` starts cleanly, and http://127.0.0.1:8000/health shows `{"status":"ok"}`.
- [ ] Create one driver account in advance so the demo is quick.
- [ ] Run the tests once: `.\venv\Scripts\python -m pytest backend/tests -q` → 16 passed.
- [ ] Have `member_2.py` open at `rank_candidates` (ranking) and `assign_and_book` (row locking). These are the two most-asked parts.
- [ ] Follow the demo script in §6.

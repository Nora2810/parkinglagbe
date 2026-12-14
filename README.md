# ParkingLagbe? — Smart Parking Management System

CSE471 (System Analysis and Design), Group 02, Lab Section 09, Fall 2026.

ParkingLagbe? is the full parking cycle in one web app: register → find a slot → book → enter/exit → pay → analyse.
It has three roles:

- **Drivers** find and book slots.
- **Attendants** handle the gates.
- **Hosts** manage slots, rates, vouchers and analytics.

| Layer    | Tech                                                          |
| -------- | ------------------------------------------------------------- |
| Backend  | Python, FastAPI, direct MySQL (`mysql-connector-python`)      |
| Frontend | HTML, CSS, JavaScript, served by the backend                  |
| Database | MySQL / MariaDB (local XAMPP works), or the team's shared TiDB Cloud database (MySQL-compatible) |

---

## Run it locally

### 1. Prerequisites

- **Python 3.11+** on your `PATH` (`python --version`).
- **MySQL or MariaDB** running on port 3306. On Windows the easiest option is **XAMPP**: open the XAMPP Control Panel and start **MySQL**. The script below can also start it for you.

### 2. One command

**Windows (PowerShell)**, from the project folder:

```powershell
.\run-local.ps1 -StartMySql -Seed
```

If PowerShell says running scripts is disabled, use:

```powershell
powershell -ExecutionPolicy Bypass -File .\run-local.ps1 -StartMySql -Seed
```

**macOS / Linux / Git Bash** (start MySQL yourself first):

```bash
./run-local.sh --seed
```

Then open **http://127.0.0.1:8000**. Interactive API docs are at http://127.0.0.1:8000/docs. Press **Ctrl+C** to stop.

### What the script does

1. Creates `venv/` and installs `requirements.txt`. It reinstalls only when that file changes.
2. Creates `backend/.env` from `backend/.env.example` if it does not exist.
3. Checks MySQL is reachable. With `-StartMySql` it starts XAMPP's MySQL if needed.
4. Creates the database named in `DB_NAME` if it does not exist.
5. With `-Seed` / `--seed`, loads demo areas, slots and the demo accounts. This is safe to re-run: it only adds
   what is missing and resets the two demo bookings `M3DEMO-01` / `M3DEMO-02`.
6. Starts the API with auto-reload. The API also serves the frontend, so one URL covers both.

Tables are created automatically when the API starts.

### Options

| PowerShell                | Bash             | What it does                                                         |
| ------------------------- | ---------------- | -------------------------------------------------------------------- |
| `-Seed`                   | `--seed`         | Load demo data before starting                                       |
| `-StartMySql`             | —                | Start XAMPP MySQL if it is not running (`-XamppDir` if not `C:\xampp`) |
| `-SeparateFrontend`       | `--separate`     | Serve the frontend on its own static server at http://127.0.0.1:5500  |
| `-Port 8001`              | `PORT=8001`      | Run the API on another port                                          |
| `-FrontendPort 5501`      | `FRONTEND_PORT=` | Port for `-SeparateFrontend`                                         |

### Database settings

Edit `backend/.env`. These defaults suit XAMPP:

```ini
DB_HOST=localhost
DB_PORT=3306
DB_USER=root
DB_PASSWORD=
DB_NAME=parkinglagbe
```

Environment variables with the same names override the file. `backend/.env` is git-ignored, so **never commit it**.

### Manual setup (without the script)

```powershell
python -m venv venv
.\venv\Scripts\activate            # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
copy backend\.env.example backend\.env   # macOS/Linux: cp ...
# create the database once, e.g. in phpMyAdmin or: CREATE DATABASE parkinglagbe;
python seed.py                     # optional demo data
uvicorn backend.app.main:app --reload --reload-dir backend
```

---

## Demo accounts

| Role   | Login                                                          |
| ------ | -------------------------------------------------------------- |
| Admin  | `admin@parkinglagbe.com` / `Admin@12345` (system admin, created by `seed.py`, development only) |
| Host   | `host@parkinglagbe.com` / `Host@12345` (created by `seed.py`, development only) |
| Driver | `demo.member3@example.com` / `DemoDriver!2026` (created by `seed.py`, development only), or sign up on the app (**Create a driver account**); passwords need 10+ characters |

After you sign in, the home page shows the links for your role.

---

## Pages

| Page                                              | Who    | Feature                                   |
| ------------------------------------------------- | ------ | ----------------------------------------- |
| `/` (`index.html`)                                | All    | Home, links per role                      |
| `/auth.html`                                      | All    | Sign in / sign up                         |
| `/members/member_1/vehicles.html`                 | Driver | M1 F1: Vehicle registration              |
| `/members/member_1/prebook.html`                  | Driver | M2 F1: Slot pre-booking and pre-payment  |
| `/host-dashboard.html`                            | Host   | Host Dashboard (home of the host panel)  |
| `/host-attendants.html`                           | Host   | Attendants: add attendants and assign them to gates |
| `/members/member_2/host-slots.html`               | Host   | M1 F2: Parking slot administration (with map and the area's gates) |
| `/members/member_2/auto-assign.html`              | Driver | M2 F2: Auto-assign the nearest slot      |
| `/members/member_2/host-vouchers.html`            | Host   | Member 2: Discount vouchers              |
| `/members/member_2/driver-vouchers.html`          | Driver | Member 2: Available vouchers             |
| `/members/member_2/host-analytics.html`           | Host   | Member 2: Host analytics and parking alerts (map) |
| `/members/member_3/availability.html`             | Driver | M1 F3: Live availability, plus booking   |
| `/members/member_3/booking-conflict.html`         | Driver | M2 F3: Booking conflict and alternatives |
| `/members/member_3/booking-presets.html`         | Driver | Save and manage repeat booking details by vehicle, area, and usual times |
| `/members/member_4/vehicle-history.html`          | Driver | M1 F4: Vehicle parking history (timeline + date filter) |
| `/members/member_4/reviews.html`                  | Driver, Host | M2 F4: Ratings and reviews |
| `/members/member_4/support.html`                  | Driver, Host, Admin | M2 F4: Support tickets |
| `/members/member_4/fines.html`                    | Driver, Host | M3 F4: Fines (driver pays; host sets rate, waives) |
| `/members/member_4/payments.html`                 | Driver | M4 F4: Payment history |
| `/attendant.html#entry-exit`                          | Attendant | App-booking check-in or walk-in check-in, optional plate photo recognition, and live expected-end/overstay display |
| `/attendant.html#entry-exit` → "Cash at exit"     | Attendant | M4 F4: record cash at the exit gate |

## API overview

| Method & path                                                     | Role   | Feature |
| ----------------------------------------------------------------- | ------ | ------- |
| `POST /api/v1/auth/register` · `login` · `logout` · `GET me`      | All    | Login and registration |
| `GET /api/v1/vehicles` · `DELETE /api/v1/vehicles/{id}`          | Driver | M1 F1: my approved vehicles / remove |
| `POST /api/v1/vehicle-requests` · `PUT /api/v1/vehicle-requests/{id}` | Driver | M1 F1: register with licence, photo and papers / edit (goes back to the admin for approval) |
| `GET /api/v1/prebook/slots`                                       | Driver | M2 F1: free slots for a vehicle + time window, with the fee quote |
| `POST /api/v1/prebook` · `POST /api/v1/prebook/{id}/pay`          | Driver | M2 F1: reserve (status Pending) / pre-pay (status Confirmed) |
| `GET /api/v1/prebook/mine`                                        | Driver | M2 F1: my pending and confirmed bookings |
| `GET/PUT /api/v1/host/rates`                                      | Host   | Hourly rate per vehicle type + slot type (used by the fee calculation) |
| `GET /api/v1/host/slots/dashboard`                                | Host   | Host Dashboard summary |
| `GET/POST /api/v1/host/slots`                                     | Host   | M1 F2: list (filters `q, area_id, floor, type, status`) / create; a slot can take several vehicle types |
| `GET/PUT/DELETE /api/v1/host/slots/{id}`                          | Host   | M1 F2: view / edit / delete (blocked if the slot has history) |
| `PATCH /api/v1/host/slots/{id}/status`                            | Host   | M1 F2: active ↔ maintenance |
| `GET /api/v1/host/slots/place-lookup` · `place-search` · `place-at` | Host   | M1 F2: find an area / search the map / name of a clicked map point (OpenStreetMap) |
| `GET /api/v1/auto-assign/areas`                                   | Driver | M2 F2: areas to choose from |
| `POST /api/v1/auto-assign/preview` · `/book`                      | Driver | M2 F2: nearest free slot / book it |
| `GET /api/v1/auto-assign/where`                                   | Driver | M2 F2: name of the place at the driver's GPS position |
| `GET/POST /api/v1/host/vouchers` · `PUT/DELETE /api/v1/host/vouchers/{id}` · `PATCH .../{id}/status` | Host | Member 2: discount vouchers |
| `GET /api/v1/vouchers/available` · `POST /api/v1/vouchers/check` · `GET/POST/DELETE /api/v1/vouchers/bookings/{id}` | Driver | Member 2: find, check and apply vouchers |
| `GET /api/v1/host/analytics` · `/live` · `POST /api/v1/host/analytics/areas/{id}/locate` | Host | Member 2: peak hours, revenue, parking alerts, area map |
| `GET /api/v1/availability/dashboard`                              | Driver | M1 F3: live availability |
| `POST /api/v1/bookings` · `PUT /api/v1/bookings/{id}` · `GET /api/v1/bookings/mine` | Driver | M2 F3: booking with conflict check |
| `GET/POST /api/v1/booking-presets` · `PUT/DELETE /api/v1/booking-presets/{id}` | Driver | Member 3: saved booking preset CRUD |
| `POST /api/v1/attendant/recognize-plate` (multipart image) | Attendant | M3 F3: Plate Recognizer scan for gate entry/exit; requires a server-side token |
| `GET /api/v1/history/vehicles` · `GET /api/v1/history/vehicles/{id}?date_from=&date_to=` | Driver | M1 F4: vehicle parking history |
| `GET /api/v1/reviews/mine` · `POST /api/v1/reviews` · `PUT /api/v1/reviews/{id}` · `GET /api/v1/reviews/slots` | Driver, Host | M2 F4: ratings and reviews |
| `GET /api/v1/support/mine` · `POST /api/v1/support` · `GET /api/v1/support/inbox` · `PATCH /api/v1/support/{id}` | Driver, Host, Admin | M2 F4: support tickets |
| `GET /api/v1/fines` · `POST /api/v1/fines/{id}/pay`                | Driver | M3 F4: my fines / pay a fine |
| `GET /api/v1/host/fines` · `PUT /api/v1/host/fines/settings` · `POST /api/v1/host/fines/{id}/waive` | Host | M3 F4: violations, fine rate, waive |
| `POST /api/v1/payments/start` · `GET /api/v1/payments/mine` · `GET /api/v1/payments/tran/{id}` | Driver | M4 F4: SSLCommerz payment, payment history |
| `POST /api/v1/payments/sslcommerz/success · fail · cancel · ipn` | SSLCommerz | M4 F4: gateway callbacks (validated with the validation API) |
| `GET /api/v1/payments/attendant/dues` · `POST /api/v1/payments/attendant/cash/{session_id}` | Attendant | M4 F4: cash at exit |

The full, clickable list is at `/docs` while the server runs.

---

## Project structure

```
backend/
  app/
    main.py               FastAPI app: includes routers, serves frontend/
    database.py           MySQL connection, table creation, shared queries
    security.py           password hashing
    members/
      common_auth.py      register / login / logout / current user, role checks (CurrentDriver, CurrentHost)
      host_dashboard.py   common: the host Dashboard summary (/api/v1/host/slots/dashboard)
      member_1.py         Nora: M1 F1 vehicle registration, M2 F1 slot pre-booking, host rates
      member_2.py         Humaira: M1 F2 slot admin
      member_2_assign.py  Humaira: M2 F2 auto-assignment of the nearest slot
      member_2_vouchers.py  Humaira: discount vouchers
      member_2_analytics.py Humaira: host analytics and parking alerts
      member_2_places.py  Humaira: Dhaka places + OpenStreetMap look-ups (shared by the files above)
      member_3.py         Abrar: M1 F3 availability, M2 F3 booking conflicts
      member_4.py         Shishir: M1 F4 parking history, M2 F4 reviews + tickets, M3 F4 fines
      member_4_payments.py  Shishir: M4 F4 payments (SSLCommerz sandbox, cash) + history
  tests/                  pytest unit tests
  .env.example            database settings template
frontend/
  index.html, auth.html   shared pages
  host-dashboard.*, host-attendants.*   shared host pages (Dashboard, Attendants)
  core/                   api.js (request helper), account.js, main.css; host-panel.css (look of
                          every host page), driver-nav.* (driver sidebar), gate-box.* (gates under a slot)
  members/member_N/       each member's pages
seed.py                   demo data
run-local.ps1 / .sh       local launcher
```

## Team members

| # | ID       | Name                       | Module 1 | Module 2 | Module 3 (revised requirements) |
| - | -------- | -------------------------- | -------- | -------- | ------------------------------- |
| 1 | 23201263 | Nuzhat Tabassum Nora       | F1 Vehicle registration | F1 Slot pre-booking | Entry/exit logging and receipts |
| 2 | 23201567 | Humaira Fairuj             | F2 Slot administration | F2 Nearest-slot assignment | Host analytics/alerts and vouchers |
| 3 | 22301170 | Abrar Zaheen               | F3 Live availability | F3 Booking conflict detection | F3 Gate plate verification with Plate Recognizer |
| 4 | 23201568 | Md Mursalin Biswas Shishir | F4 Vehicle parking history | F4 Reviews and support | F3 Fines/violation tracking |

The revised requirements file is `CSE471_S9_G2_Requirements_new.pdf`; it supersedes the earlier PDF where assignments differ. Member 3's Module 4 row is blank in that file. Overstay duration can be detected and displayed during an active parking session, while fine calculation and violation records remain Member 4's responsibility.

### Plate recognition setup

The attendant's Entry & Exit panel has separate app-booking and walk-in modes. Booking check-in verifies the selected booking's plate, status, slot, and arrival time against the database. Walk-in check-in requires a free slot and expected stay duration, then creates an active parking session with an expected exit time so the slot appears occupied in live availability. Walk-ins do not create booking fines.

The driver availability dashboard marks active sessions and bookings happening now as **Occupied**, and upcoming bookings as **Reserved later**. This keeps current occupancy clear while still showing booked slots.

Pending bookings have a five-minute payment window measured from the booking creation time. The app shows the countdown, expires unpaid bookings automatically, and opens a selected pending booking's payment step from **My Bookings**. When the scheduled end time passes, a confirmed booking is marked **completed**, whether or not an attendant recorded arrival. Payments are confirmed in place when using the simulated payment path; configured gateway payments still require provider verification.

My Bookings shows **Checked in** while an attendee has an active parking session for that booking, and refreshes the status while the page stays open. Attendants collect the estimated walk-in fee in cash at entry; if actual parking costs more, only the remaining balance is due at exit.

Drivers can save repeat-trip presets containing an approved vehicle, parking area, and usual start/end times. The driver dashboard links to a presets page with create, list, edit, and delete actions. **Book again** opens the existing pre-booking page with the saved details filled in; the driver chooses an available slot and submits the usual booking, with the normal availability and conflict checks.

### Current gate-flow integration notes

- App bookings and walk-ins use separate entry flows. App bookings are matched to their active database booking and are already paid before entry.
- For walk-ins, the attendant selects an expected stay. The UI quotes the estimated total, requires confirmation that cash was collected, then records both the parking session and an entry payment.
- At exit, the Member 4 attendant dues endpoint subtracts paid entry amounts from the final walk-in fee and collects only any remaining balance plus pending fines. This integration extends `backend/app/members/member_4_payments.py` and `frontend/members/member_4/attendant-cash.js`; coordinate future edits to those files with Member 4.
- Walk-in expected exit time is stored in `parking_sessions.expected_exit_at`. `ensure_attendant_schema()` adds this nullable column to existing databases at application startup; new database setup must keep this field available as well.
- The gate entry/exit controls share aligned layout rules in `frontend/attendant.css`.

The panel can upload a plate photo to the backend endpoint, which sends it to Plate Recognizer Snapshot Cloud and returns the recognized plate for staff review. This is an external API and the photo is sent to the provider. Bengali-script plates are not reliably recognized by the current provider/integration; attendants need to correct the plate in English or enter it manually. Keep the provider token in the ignored `backend/.env` file:

```ini
PLATE_RECOGNIZER_TOKEN=your_token
```

Without a token, the attendant can still enter a plate manually. Never put the token in JavaScript or commit it. Plate Recognizer also offers an on-premise SDK, which needs a separate local deployment.

Member 4, Module 3 F4 (Fine calculation & violation tracking): when the attendant records the exit of a
booked vehicle after its booking ended, a fine is created automatically: the host's fine rate per hour ×
every started hour past the grace period (defaults: BDT 50/hour, 10 minutes grace; each host can change
them on **Rates & Fines**). Fines are Pending, Paid or Waived, and show up in the vehicle's history.

Member 4, Module 4 F4 (Payment & payment history): Card and Online (incl. bKash) payments for pre-bookings
and fines go through a payment gateway sandbox, **shurjoPay** or **SSLCommerz**. Add one of these to
`backend/.env`:

```ini
# shurjoPay sandbox (public test account, no sign-up needed)
PAYMENT_GATEWAY=shurjopay
SHURJOPAY_USERNAME=sp_sandbox
SHURJOPAY_PASSWORD="pyyk97hu&6u6"
SHURJOPAY_PREFIX=NOK
SHURJOPAY_API=https://sandbox.shurjopayment.com

# or SSLCommerz sandbox (Store ID and password from https://developer.sslcommerz.com/registration/)
# PAYMENT_GATEWAY=sslcommerz
# SSLCOMMERZ_STORE_ID=your_store_id
# SSLCOMMERZ_STORE_PASSWORD=your_store_password
# SSLCOMMERZ_SANDBOX=true
```

Keep the quotes around the shurjoPay password (it contains `&`). Without these lines the app still uses
shurjoPay's public sandbox account (built in), so payments work for every teammate. Set
`PAYMENT_GATEWAY=simulated` to use the old simulated payment instead. In the sandbox no real money moves.

## Tests

```powershell
.\venv\Scripts\python -m pip install pytest
.\venv\Scripts\python -m pytest backend/tests -q
```

## Troubleshooting

- **"MySQL is not reachable on localhost:3306"**: start MySQL in XAMPP, or run the script with `-StartMySql`. If you use a password, set `DB_PASSWORD` in `backend/.env`.
- **"Access denied for user"**: fix `DB_USER` / `DB_PASSWORD` in `backend/.env`.
- **Port 8000 already in use**: use `-Port 8001` (Bash: `PORT=8001 ./run-local.sh`).
- **Pages keep loading and never open**: more than one copy of the server is running (for example in several
  VS Code terminals). On Windows they can all sit on port 8000 and requests go to an old, stuck copy. Press
  **Ctrl+C** in every terminal that runs the server (or close those terminals), then start **one** server again.
  To stop them all at once: `Get-Process python | Stop-Process -Force`.
- **Pages take a few seconds to fill in**: normal with the shared TiDB Cloud database, which is far away.
- **Page says "Cannot reach the server"**: make sure the API is running. If the frontend is on another port, add `?api=http://127.0.0.1:<api-port>` to the page URL.
- **Sign-in redirects back to the home page**: each page is limited to one role. For example, the host panel needs the host account and auto-assign needs a driver account.

## Team rules

- Work on your own branch and merge to `main` through a pull request.
- Put your code in `backend/app/members/member_N.py` (or `member_N_<feature>.py` files) and `frontend/members/member_N/`. Tell the group before changing shared files (`main.py`, `database.py`, `common_auth.py`, `core/`, `seed.py`).
- Never commit `backend/.env` or passwords.

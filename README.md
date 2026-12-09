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
| Database | MySQL / MariaDB (local XAMPP works)                           |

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
5. With `-Seed` / `--seed`, loads demo areas, slots and the demo host account. This is safe to re-run.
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
| Driver | Sign up on the app (**Create a driver account**); passwords need 10+ characters |

After you sign in, the home page shows the links for your role.

---

## Pages

| Page                                              | Who    | Feature                                   |
| ------------------------------------------------- | ------ | ----------------------------------------- |
| `/` (`index.html`)                                | All    | Home, links per role                      |
| `/auth.html`                                      | All    | Sign in / sign up                         |
| `/members/member_1/vehicles.html`                 | Driver | M1 F1: Vehicle registration              |
| `/members/member_1/prebook.html`                  | Driver | M2 F1: Slot pre-booking and pre-payment  |
| `/members/member_2/host-slots.html`               | Host   | M1 F2: Parking slot administration       |
| `/members/member_2/auto-assign.html`              | Driver | M2 F2: Auto-assign the nearest slot      |
| `/members/member_3/availability.html`             | Driver | M1 F3: Live availability, plus booking   |
| `/members/member_3/booking-conflict.html`         | Driver | M2 F3: Booking conflict and alternatives |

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
| `GET/POST /api/v1/host/slots`                                     | Host   | M1 F2: list (filters `q, area_id, floor, type, status`) / create |
| `GET/PUT/DELETE /api/v1/host/slots/{id}`                          | Host   | M1 F2: view / edit / delete (blocked if the slot has history) |
| `PATCH /api/v1/host/slots/{id}/status`                            | Host   | M1 F2: active ↔ maintenance |
| `GET /api/v1/auto-assign/areas`                                   | Driver | M2 F2: areas to choose from |
| `POST /api/v1/auto-assign/preview` · `/book`                      | Driver | M2 F2: nearest free slot / book it |
| `GET /api/v1/availability/dashboard`                              | Driver | M1 F3: live availability |
| `POST /api/v1/bookings` · `PUT /api/v1/bookings/{id}` · `GET /api/v1/bookings/mine` | Driver | M2 F3: booking with conflict check |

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
      common_auth.py      register / login / logout / current user, role checks
      member_1.py         Nora: M1 F1 vehicle registration, M2 F1 slot pre-booking, host rates
      member_2.py         Humaira: M1 F2 slot admin, M2 F2 auto-assignment
      member_3.py         Abrar: M1 F3 availability, M2 F3 booking conflicts
  tests/                  pytest unit tests
  .env.example            database settings template
frontend/
  index.html, auth.html   shared pages
  core/                   api.js (request helper), account.js, main.css
  members/member_N/       each member's pages
seed.py                   demo data
run-local.ps1 / .sh       local launcher
```

## Team members

| # | ID       | Name                       | Module 1 (Vehicles & Slots)   | Module 2 (Booking)            |
| - | -------- | -------------------------- | ----------------------------- | ----------------------------- |
| 1 | 23201263 | Nuzhat Tabassum Nora       | F1 Vehicle registration       | F1 Slot pre-booking           |
| 2 | 23201567 | Humaira Fairuj             | F2 Slot administration        | F2 Auto-assign nearest slot   |
| 3 | 22301170 | Abrar Zaheen               | F3 Live availability          | F3 Booking conflict detection |
| 4 | 23201568 | Md Mursalin Biswas Shishir | F4 Vehicle parking history    | F4 Modify / cancel booking    |

## Tests

```powershell
.\venv\Scripts\python -m pip install pytest
.\venv\Scripts\python -m pytest backend/tests -q
```

## Troubleshooting

- **"MySQL is not reachable on localhost:3306"**: start MySQL in XAMPP, or run the script with `-StartMySql`. If you use a password, set `DB_PASSWORD` in `backend/.env`.
- **"Access denied for user"**: fix `DB_USER` / `DB_PASSWORD` in `backend/.env`.
- **Port 8000 already in use**: use `-Port 8001` (Bash: `PORT=8001 ./run-local.sh`).
- **Page says "Cannot reach the server"**: make sure the API is running. If the frontend is on another port, add `?api=http://127.0.0.1:<api-port>` to the page URL.
- **Sign-in redirects back to the home page**: each page is limited to one role. For example, the host panel needs the host account and auto-assign needs a driver account.

## Team rules

- Work on your own branch and merge to `main` through a pull request.
- Put your code in `backend/app/members/member_N.py` and `frontend/members/member_N/`. Tell the group before changing shared files (`main.py`, `database.py`, `common_auth.py`, `core/`, `seed.py`).
- Never commit `backend/.env` or passwords.

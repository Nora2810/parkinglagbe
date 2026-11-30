# ParkingLagbe? (Smart Parking Management System)

CSE471 Group 02. FastAPI + SQLAlchemy + MySQL (TiDB Cloud), HTML/Tailwind/JS frontend.

## Setup (every member)

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
```

Open `.env` and set `DATABASE_URL` (the team lead shares the host and password privately; never commit it).
End the URL with **your own database name** (e.g. `parking_nora`); it is created automatically on the first `alembic upgrade head`. Then:

```bash
alembic upgrade head             # creates the database + all tables (or updates them)
python seed.py                   # demo data (safe to re-run)
uvicorn app.main:app --reload
```

API docs: http://127.0.0.1:8000/docs, health check: http://127.0.0.1:8000/health

Demo logins (development only): `host@parkinglagbe.com` / `Host@1234`, `attendant@parkinglagbe.com` / `Attendant@1234`, `driver@parkinglagbe.com` / `Driver@1234`.

## Changing the database (IMPORTANT, 4 people share one DB)

Never edit tables by hand and never use `create_all`. Instead:

1. Edit or add your model in `app/models/`, and import it in `app/models/__init__.py`.
2. `alembic revision --autogenerate -m "short description"`
3. Check the new file in `alembic/versions/`, commit it with your model change.
4. After pulling a teammate's migration, run `alembic upgrade head`.

If two people create a migration at the same time, tell the group, the second one must be re-created after pulling the first.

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

## Team rules

- One branch per feature (`feature/<module>-<name>`), merge to `main` through a pull request.
- Only edit your own router/model files. Shared files (`core/`, `main.py`, `models/__init__.py`) change only after telling the group.
- Never commit `.env`.

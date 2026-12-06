from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.routers import (
    analytics,
    auth,
    auto_assign,
    availability,
    booking_manage,
    bookings,
    entry_exit,
    history,
    host_slots,
    payments,
    slots,
    vehicles,
)

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"

# Tables are created by Alembic migrations: run `alembic upgrade head`.
app = FastAPI(title=settings.app_name)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

for module in (auth, vehicles, slots, bookings, entry_exit, payments, analytics, history, booking_manage,
               host_slots, availability, auto_assign):
    app.include_router(module.router)
app.include_router(auth.v1_router)  # /api/v1/auth/* (used by the Sign in page)


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok", "app": settings.app_name}


@app.get("/my-bookings", include_in_schema=False)
def my_bookings_page():
    """Booking Modification & Cancellation page (driver)."""
    return FileResponse(BASE_DIR / "templates" / "my_bookings.html")


@app.get("/history", include_in_schema=False)
def history_page():
    """Vehicle Parking History page (driver)."""
    return FileResponse(BASE_DIR / "templates" / "history.html")


# Home page, Sign in / Create account, host panel, availability, auto-assign, booking conflict screens.
# Mounted last so it never hides an API route.
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

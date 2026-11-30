from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.routers import (
    analytics,
    auth,
    bookings,
    entry_exit,
    payments,
    slots,
    vehicles,
)

BASE_DIR = Path(__file__).resolve().parent

# Tables are created by Alembic migrations: run `alembic upgrade head`.
app = FastAPI(title=settings.app_name)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

for module in (auth, vehicles, slots, bookings, entry_exit, payments, analytics):
    app.include_router(module.router)


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok", "app": settings.app_name}

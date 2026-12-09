"""Core API entry point. Feature routes live in their member modules."""

import asyncio
from contextlib import suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.app.database import init_db
from backend.app.members.member_1 import (ensure_member_1_schema,
                                          prebooking_expiry_loop,
                                          prebook_router as member_1_prebook_router,
                                          rates_router as member_1_rates_router,
                                          vehicles_router as member_1_vehicles_router)
from backend.app.members.member_2 import (assign_router as member_2_assign_router,
                                          ensure_member_2_schema,
                                          host_router as member_2_host_router)
from backend.app.members.member_3 import router as member_3_router
from backend.app.members.attendants import (attendant_router, ensure_attendant_schema,
                                            host_router as attendants_host_router,
                                            login_router as attendant_login_router)
from backend.app.members.common_auth import router as common_auth_router
from backend.app.members.profile import ensure_profile_schema, router as profile_router
from backend.app.members.system_admin import (admin_router as system_admin_router,
                                              ensure_admin_schema,
                                              requests_router as vehicle_requests_router)
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    ensure_member_2_schema()
    ensure_member_1_schema()
    ensure_admin_schema()  # after Member 1: adds approval columns to vehicles
    ensure_profile_schema()  # profile picture columns on users
    ensure_attendant_schema()  # attendants table; who recorded each entry/exit
    # Member 1: cancel pre-bookings not paid within 5 minutes, so their slots free up.
    expiry = asyncio.create_task(prebooking_expiry_loop())
    yield
    expiry.cancel()
    with suppress(asyncio.CancelledError):
        await expiry

app = FastAPI(title="ParkingLagbe API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(member_1_vehicles_router)
app.include_router(member_1_prebook_router)
app.include_router(member_1_rates_router)
app.include_router(member_2_host_router)
app.include_router(member_2_assign_router)
app.include_router(member_3_router)
app.include_router(common_auth_router)
app.include_router(vehicle_requests_router)
app.include_router(system_admin_router)
app.include_router(profile_router)
app.include_router(attendant_login_router)
app.include_router(attendants_host_router)
app.include_router(attendant_router)
frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

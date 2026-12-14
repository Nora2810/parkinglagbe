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
from backend.app.members.member_2 import ensure_member_2_schema, host_router as member_2_host_router
from backend.app.members.member_2_assign import assign_router as member_2_assign_router  # Member 2: one file per feature
from backend.app.members.member_3 import router as member_3_router
from backend.app.members.host_dashboard import router as host_dashboard_router  # common: host Dashboard
from backend.app.members.gates import ensure_gate_schema, router as gates_router
from backend.app.members.attendants import (attendant_router, ensure_attendant_schema,
                                            host_router as attendants_host_router,
                                            login_router as attendant_login_router)
from backend.app.members.common_auth import router as common_auth_router
from backend.app.members.member_4 import (ensure_member_4_schema, fine_sync_loop,
                                          fines_router as member_4_fines_router,
                                          history_router as member_4_history_router,
                                          host_fines_router as member_4_host_fines_router,
                                          reviews_router as member_4_reviews_router,
                                          support_router as member_4_support_router)
from backend.app.members.member_4_payments import (ensure_payments_schema,
                                                   payments_router as member_4_payments_router)
from backend.app.members.profile import ensure_profile_schema, router as profile_router
# Member 1 (Nora)'s part: invoices and PDF receipts
from backend.app.members.member_1 import (ensure_invoice_schema, invoice_loop,
                                          invoices_router as member_1_invoices_router)
# Member 2 (Humaira)'s part: discount vouchers
from backend.app.members.member_2_analytics import analytics_router as member_2_analytics_router  # Member 2 (Humaira)'s part
from backend.app.members.member_2_vouchers import (ensure_voucher_schema,
                                                   voucher_driver_router,
                                                   voucher_host_router)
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
    ensure_gate_schema()  # gates + which gate logged each entry/exit (before the attendants)
    ensure_attendant_schema()  # attendants table; who recorded each entry/exit
    ensure_member_4_schema()  # Member 4: fines, reviews, support tickets
    ensure_payments_schema()  # Member 4: payments (SSLCommerz / cash)
    ensure_voucher_schema()  # Member 2 (Humaira)'s part: discount vouchers and the discount each booking got
    ensure_invoice_schema()  # Member 1 (Nora)'s part: an invoice for every completed payment
    # Member 1: cancel pre-bookings not paid within 5 minutes, so their slots free up.
    expiry = asyncio.create_task(prebooking_expiry_loop())
    # Member 4: turn overstays recorded at exit into fines.
    fines = asyncio.create_task(fine_sync_loop())
    # Member 1 (Nora)'s part: invoices for new payments, and their receipt emails (Gmail API).
    invoices = asyncio.create_task(invoice_loop())
    yield
    for task in (expiry, fines, invoices):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

app = FastAPI(title="ParkingLagbe API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def recheck_pages(request, call_next):
    """Member 2 (Humaira)'s part: browsers must re-check .html pages with the
    server (a quick 304 when unchanged), so an updated page is never shown from
    an old cached copy. Scripts and styles already use ?v= numbers."""
    response = await call_next(request)
    path = request.url.path
    if path.endswith(".html") or path.endswith("/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(member_1_vehicles_router)
app.include_router(member_1_prebook_router)
app.include_router(member_1_rates_router)
app.include_router(host_dashboard_router)  # before member_2_host_router: /dashboard is not a slot id
app.include_router(member_2_host_router)
app.include_router(member_2_assign_router)
app.include_router(member_2_analytics_router)  # Member 2 (Humaira)'s part: host analytics & alerts
app.include_router(member_3_router)
app.include_router(common_auth_router)
app.include_router(vehicle_requests_router)
app.include_router(system_admin_router)
app.include_router(profile_router)
app.include_router(attendant_login_router)
app.include_router(attendants_host_router)
app.include_router(gates_router)
app.include_router(attendant_router)
app.include_router(member_4_history_router)
app.include_router(member_4_fines_router)
app.include_router(member_4_host_fines_router)
app.include_router(member_4_reviews_router)
app.include_router(member_4_support_router)
app.include_router(member_4_payments_router)
app.include_router(voucher_host_router)  # Member 2 (Humaira)'s part: discount vouchers
app.include_router(voucher_driver_router)
app.include_router(member_1_invoices_router)  # Member 1 (Nora)'s part: invoices and PDF receipts
frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

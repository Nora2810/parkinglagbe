"""Nuzhat Tabassum Nora (23201263): Module 1 F1 and Module 2 F1.

Module 1 F1 - Vehicle Registration (driver)
    GET    /api/v1/vehicles          my approved vehicles (the ones that can be booked)
    DELETE /api/v1/vehicles/{id}     remove an approved vehicle

    Registering and editing go through the "My Vehicles" page only, which uses
    the vehicle request routes (system_admin.py):
    POST   /api/v1/vehicle-requests        register: plate, type, licence, photo, papers
    PUT    /api/v1/vehicle-requests/{id}   edit; the vehicle goes back to the admin
    A vehicle is registered only after the admin approves it with all its
    documents. Editing a vehicle that is still waiting just updates the request;
    editing an approved vehicle sends it back for approval, and it cannot be
    booked until the admin approves it again.

    A plate number belongs to exactly one account. Plates are compared with
    case, spaces and hyphens ignored, so "dhaka-metro-ga-11-1234" and
    "DHAKA METRO GA 11 1234" are the same vehicle. A vehicle with upcoming
    bookings cannot be removed or edited, because bookings point at the plate.

Module 2 F1 - Slot Pre-Booking (driver)
    GET    /api/v1/prebook/slots     free slots for a vehicle + window, with the fee quote
    POST   /api/v1/prebook           reserve a slot -> booking in "pending" status
    POST   /api/v1/prebook/{id}/pay  pre-pay -> booking becomes "confirmed"
    GET    /api/v1/prebook/mine      my pending / confirmed bookings that have not ended

    Fee = hourly rate (by vehicle type and slot type) x billed hours, where the
    duration is rounded up to whole hours (minimum 1). The booking stays
    "pending" until the pre-payment is verified.

    Payment deadline: a pre-booking must be paid within 5 minutes of reserving
    it. After that it is cancelled automatically and the slot is free again.
    A background check runs every few seconds (prebooking_expiry_loop, started
    in main.py) so every page sees the slot freed, and the pre-booking routes
    also cancel overdue bookings themselves before they look at slots. Paying
    after the deadline is refused.

Host rates (needed by the fee calculation)
    GET/PUT /api/v1/host/rates       hourly rate per vehicle type + slot type

Payment note: process_prepayment() is a simulated gateway so the flow works
end to end in development. Member 4's SSLCommerz integration should replace
it, and call mark_booking_paid() from its payment-status callback.
"""

from __future__ import annotations

import asyncio
import logging
import math
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from backend.app.database import assign_booking_owner, get_db, utcnow
from backend.app.members.common_auth import CurrentDriver
from backend.app.members.member_2 import CurrentHost, _free_candidates, floor_level
from backend.app.members.member_3 import (
    SlotType,
    booking_conflict_error,
    find_booking_conflict,
    lock_bookable_slot,
    normalize_datetime,
    validate_booking_window,
)

vehicles_router = APIRouter(prefix="/api/v1/vehicles", tags=["vehicles"])
prebook_router = APIRouter(prefix="/api/v1/prebook", tags=["pre-booking"])
rates_router = APIRouter(prefix="/api/v1/host/rates", tags=["host rates"])

CURRENCY = "BDT"
MAX_BOOKING_HOURS = 24
PAYMENT_WINDOW = timedelta(minutes=5)  # time to pay after reserving, else auto-cancelled
EXPIRY_CHECK_SECONDS = 15              # how often the background check runs

logger = logging.getLogger(__name__)
PREPAYMENT_METHODS = ("Card", "Online")

# Starting rates (BDT per hour) so fees work before the host configures anything.
DEFAULT_RATES = {"Car": 60, "Bike": 20, "Electric": 70, "Handicap": 40}

# SQL twin of plate_key(): booking plates are free text from other features.
BOOKING_PLATE_KEY = "REPLACE(REPLACE(UPPER(b.vehicle_plate), ' ', ''), '-', '')"


# ---------------------------------------------------------------------------
# Schema (idempotent; called on startup and from seed.py)
# ---------------------------------------------------------------------------


def ensure_member_1_schema() -> None:
    statements = (
        """CREATE TABLE IF NOT EXISTS vehicles (
            id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL,
            plate VARCHAR(30) NOT NULL, plate_key VARCHAR(30) NOT NULL UNIQUE,
            vehicle_type VARCHAR(20) NOT NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
            INDEX ix_vehicles_user (user_id),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS parking_rates (
            vehicle_type VARCHAR(20) NOT NULL, slot_type VARCHAR(20) NOT NULL,
            hourly_rate DECIMAL(10,2) NOT NULL, updated_at DATETIME NOT NULL,
            PRIMARY KEY (vehicle_type, slot_type))""",
        """CREATE TABLE IF NOT EXISTS prebooking_details (
            booking_id INT PRIMARY KEY, vehicle_id INT NULL,
            vehicle_type VARCHAR(20) NOT NULL, slot_type VARCHAR(20) NOT NULL,
            hourly_rate DECIMAL(10,2) NOT NULL, billed_hours INT NOT NULL,
            amount DECIMAL(10,2) NOT NULL,
            payment_status VARCHAR(10) NOT NULL DEFAULT 'unpaid',
            payment_method VARCHAR(20) NULL, transaction_ref VARCHAR(60) NULL,
            paid_at DATETIME NULL, created_at DATETIME NOT NULL,
            FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE,
            FOREIGN KEY (vehicle_id) REFERENCES vehicles(id) ON DELETE SET NULL)""",
    )
    db = get_db()
    cursor = db.cursor()
    try:
        for statement in statements:
            cursor.execute(statement)
        now = utcnow()
        for vehicle_type, rate in DEFAULT_RATES.items():
            cursor.execute("""INSERT IGNORE INTO parking_rates
                              (vehicle_type, slot_type, hourly_rate, updated_at)
                              VALUES (%s, %s, %s, %s)""", (vehicle_type, vehicle_type, rate, now))
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Pure helpers (unit tested in backend/tests/test_member_1.py)
# ---------------------------------------------------------------------------


def clean_plate(raw: str) -> str:
    """Tidy a plate for display: upper case, single spaces. Raises ValueError."""
    plate = " ".join(str(raw).upper().split())
    if not 2 <= len(plate) <= 30:
        raise ValueError("Plate number must be 2 to 30 characters.")
    if not all((ch.isascii() and ch.isalnum()) or ch in " -" for ch in plate):
        raise ValueError("Use English letters, digits, spaces and hyphens only "
                         "(e.g. DHAKA METRO GA 11-1234).")
    if sum(ch.isalnum() for ch in plate) < 2:
        raise ValueError("Enter a valid plate number.")
    return plate


def plate_key(plate: str) -> str:
    """Identity of a plate: case, spaces and hyphens do not matter."""
    return "".join(ch for ch in plate.upper() if ch.isalnum())


def billed_hours(start_at: datetime, end_at: datetime) -> int:
    """Whole hours billed: the duration rounded up, at least 1."""
    return max(1, math.ceil((end_at - start_at).total_seconds() / 3600))


def fee_breakdown(vehicle_type: str, slot_type: str, hourly_rate: Decimal | float | int,
                  start_at: datetime, end_at: datetime) -> dict:
    rate = Decimal(str(hourly_rate)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    hours = billed_hours(start_at, end_at)
    amount = (rate * hours).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return {
        "vehicle_type": vehicle_type, "slot_type": slot_type,
        "duration_minutes": int((end_at - start_at).total_seconds() // 60),
        "billed_hours": hours, "hourly_rate": float(rate),
        "amount": float(amount), "currency": CURRENCY,
    }


def validate_duration(start_at: datetime, end_at: datetime) -> None:
    if (end_at - start_at).total_seconds() > MAX_BOOKING_HOURS * 3600:
        raise HTTPException(status_code=422,
                            detail=f"A booking can be at most {MAX_BOOKING_HOURS} hours long.")


def payment_due_at(reserved_at: datetime) -> datetime:
    """When an unpaid pre-booking is cancelled."""
    return reserved_at + PAYMENT_WINDOW


def payment_seconds_left(reserved_at: datetime, now: datetime) -> int:
    """Whole seconds left to pay (rounded up), never below 0."""
    return max(0, math.ceil((payment_due_at(reserved_at) - now).total_seconds()))


def as_utc(value: datetime | None) -> datetime | None:
    """Stored datetimes are naive UTC; tag them so browsers show local time."""
    return None if value is None else value.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Module 1 F1: vehicle registration
# ---------------------------------------------------------------------------


class VehicleOut(BaseModel):
    id: int
    plate: str
    vehicle_type: SlotType
    license_no: str | None = None   # from the papers sent with the vehicle (pre-fills Edit)
    upcoming_bookings: int = 0


def _upcoming_counts(cursor, user_id: int) -> dict[str, int]:
    """Active, not-yet-ended bookings of this driver, keyed by plate_key."""
    cursor.execute(f"""
        SELECT {BOOKING_PLATE_KEY} AS k, COUNT(*) AS n
        FROM bookings b JOIN booking_owners o ON o.booking_id = b.id
        WHERE o.user_id = %s AND b.status IN ('pending', 'confirmed') AND b.end_at > %s
        GROUP BY k
    """, (user_id, utcnow()))
    return {row["k"]: int(row["n"]) for row in cursor.fetchall()}


def _vehicle_out(row: dict, counts: dict[str, int]) -> VehicleOut:
    return VehicleOut(id=row["id"], plate=row["plate"],
                      vehicle_type=SlotType(row["vehicle_type"]),
                      license_no=row.get("license_no"),
                      upcoming_bookings=counts.get(row["plate_key"], 0))


def _own_vehicle(cursor, vehicle_id: int, user_id: int) -> dict:
    cursor.execute("""SELECT id, user_id, plate, plate_key, vehicle_type
                      FROM vehicles WHERE id = %s AND user_id = %s
                        AND approval_status = 'approved'""", (vehicle_id, user_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Vehicle not found.")
    return row


@vehicles_router.get("")
def list_vehicles(user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT v.id, v.plate, v.plate_key, v.vehicle_type, d.license_no
                          FROM vehicles v LEFT JOIN vehicle_documents d ON d.vehicle_id = v.id
                          WHERE v.user_id = %s AND v.approval_status = 'approved'
                          ORDER BY v.created_at, v.id""", (user["id"],))
        rows = list(cursor.fetchall())
        counts = _upcoming_counts(cursor, user["id"])
        return {"vehicles": [_vehicle_out(row, counts) for row in rows]}
    finally:
        cursor.close()
        db.close()


@vehicles_router.delete("/{vehicle_id}", status_code=204)
def remove_vehicle(vehicle_id: int, user: CurrentDriver) -> Response:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        vehicle = _own_vehicle(cursor, vehicle_id, user["id"])
        if _upcoming_counts(cursor, user["id"]).get(vehicle["plate_key"], 0):
            raise HTTPException(status_code=409, detail=(
                "This vehicle has upcoming bookings and cannot be removed yet. "
                "Cancel or finish those bookings first."))
        cursor.execute("DELETE FROM vehicles WHERE id = %s", (vehicle_id,))
        db.commit()
        return Response(status_code=204)
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Host rates (used by the fee calculation)
# ---------------------------------------------------------------------------


class RateIn(BaseModel):
    vehicle_type: SlotType
    slot_type: SlotType
    hourly_rate: Decimal = Field(gt=0, le=100000, decimal_places=2)


def lookup_rate(cursor, vehicle_type: str, slot_type: str) -> Decimal | None:
    cursor.execute("""SELECT hourly_rate FROM parking_rates
                      WHERE vehicle_type = %s AND slot_type = %s""", (vehicle_type, slot_type))
    row = cursor.fetchone()
    return None if row is None else Decimal(row["hourly_rate"])


def require_rate(cursor, vehicle_type: str, slot_type: str) -> Decimal:
    rate = lookup_rate(cursor, vehicle_type, slot_type)
    if rate is None:
        raise HTTPException(status_code=409, detail=(
            f"No hourly rate is set for {vehicle_type} vehicles in {slot_type} slots yet. "
            "Ask the host to configure it."))
    return rate


@rates_router.get("")
def list_rates(host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT vehicle_type, slot_type, hourly_rate FROM parking_rates
                          ORDER BY vehicle_type, slot_type""")
        return {"currency": CURRENCY, "types": [t.value for t in SlotType],
                "rates": [{**row, "hourly_rate": float(row["hourly_rate"])}
                          for row in cursor.fetchall()]}
    finally:
        cursor.close()
        db.close()


@rates_router.put("")
def set_rate(payload: RateIn, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""INSERT INTO parking_rates (vehicle_type, slot_type, hourly_rate, updated_at)
                          VALUES (%s, %s, %s, %s)
                          ON DUPLICATE KEY UPDATE hourly_rate = VALUES(hourly_rate),
                                                  updated_at = VALUES(updated_at)""",
                       (payload.vehicle_type.value, payload.slot_type.value,
                        payload.hourly_rate, utcnow()))
        db.commit()
        return {"vehicle_type": payload.vehicle_type.value, "slot_type": payload.slot_type.value,
                "hourly_rate": float(payload.hourly_rate), "currency": CURRENCY}
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Module 2 F1: slot pre-booking
# ---------------------------------------------------------------------------


class PrebookRequest(BaseModel):
    vehicle_id: int = Field(gt=0)
    slot_id: int = Field(gt=0)
    start_at: datetime
    end_at: datetime
    voucher_code: str | None = Field(default=None, max_length=40)  # Member 2 (Humaira)'s part: discount voucher


class PayRequest(BaseModel):
    method: Literal["Card", "Online"]


class FeeBreakdown(BaseModel):
    vehicle_type: str
    slot_type: str
    duration_minutes: int
    billed_hours: int
    hourly_rate: float
    amount: float
    currency: str = CURRENCY


class PaymentInfo(BaseModel):
    status: str  # "unpaid" or "paid"
    method: str | None = None
    reference: str | None = None
    paid_at: datetime | None = None


class VoucherApplied(BaseModel):  # Member 2 (Humaira)'s part: discount voucher used on this booking
    code: str
    original_amount: float
    discount_amount: float


class PrebookingOut(BaseModel):
    id: int
    status: str  # pending / confirmed / cancelled (not paid in time, or Member 4's feature)
    vehicle_plate: str
    slot_id: int
    slot_code: str
    area_name: str
    floor: str
    slot_type: str
    start_at: datetime
    end_at: datetime
    fee: FeeBreakdown | None
    payment: PaymentInfo
    # Set while a pre-booking waits for payment: pay before this or it is cancelled.
    payment_due_at: datetime | None = None
    payment_seconds_left: int | None = None
    voucher: VoucherApplied | None = None  # Member 2 (Humaira)'s part; fee.amount is already after this discount


@dataclass(frozen=True)
class PaymentResult:
    success: bool
    reference: str | None = None
    message: str = ""


def process_prepayment(*, booking_id: int, amount: Decimal, method: str) -> PaymentResult:
    """Simulated payment gateway (development).

    Replace with the SSLCommerz sandbox call (Member 4). SSLCommerz is a
    redirect + status callback, so the real version would start the payment
    here and call mark_booking_paid() when the callback verifies it. No card
    details are ever collected or stored by this app.
    """
    return PaymentResult(True, f"SIM-{booking_id}-{secrets.token_hex(4).upper()}")


EXPIRED_MESSAGE = ("You did not pay within 5 minutes, so this booking was cancelled and the "
                   "slot was released. Please book again.")


def expire_unpaid_prebookings(cursor) -> int:
    """Cancel unpaid holds after five minutes and complete confirmed bookings after their end."""
    now = utcnow()
    cursor.execute("""UPDATE bookings SET status = 'completed', updated_at = %s
                      WHERE status = 'confirmed' AND end_at <= %s""", (now, now))
    cursor.execute("""UPDATE bookings b LEFT JOIN prebooking_details d ON d.booking_id = b.id
                      SET b.status = 'cancelled', b.updated_at = %s
                      WHERE b.status = 'pending' AND COALESCE(d.payment_status, 'unpaid') = 'unpaid'
                        AND b.created_at <= %s""", (now, now - PAYMENT_WINDOW))
    return cursor.rowcount


def _expire_now() -> int:
    db = get_db()
    cursor = db.cursor()
    try:
        count = expire_unpaid_prebookings(cursor)
        db.commit()
        return count
    finally:
        cursor.close()
        db.close()


async def prebooking_expiry_loop(interval: float = EXPIRY_CHECK_SECONDS) -> None:
    """Background task: expires unpaid pending bookings and completes ended confirmed bookings."""
    while True:
        try:
            count = await asyncio.to_thread(_expire_now)
            if count:
                logger.info("Cancelled %s unpaid pre-booking(s) after the payment deadline.", count)
        except Exception:  # keep running if the database is briefly unreachable
            logger.exception("Could not cancel unpaid pre-bookings")
        await asyncio.sleep(interval)


def mark_booking_paid(cursor, booking_id: int, method: str, reference: str | None) -> None:
    """Record a verified pre-payment and confirm the booking."""
    now = utcnow()
    cursor.execute("""UPDATE prebooking_details SET payment_status = 'paid', payment_method = %s,
                      transaction_ref = %s, paid_at = %s WHERE booking_id = %s""",
                   (method, reference, now, booking_id))
    cursor.execute("""UPDATE bookings SET status = 'confirmed', updated_at = %s
                      WHERE id = %s AND status = 'pending'""", (now, booking_id))


VIEW_SELECT = """
    SELECT b.id, b.slot_id, b.vehicle_plate, b.start_at, b.end_at, b.status,
           s.code AS slot_code, s.floor, s.slot_type, a.name AS area_name,
           d.booking_id AS has_details, d.vehicle_type AS d_vehicle_type,
           d.slot_type AS d_slot_type, d.hourly_rate, d.billed_hours, d.amount,
           d.payment_status, d.payment_method, d.transaction_ref, d.paid_at,
           b.created_at AS reserved_at,
           /* Member 2 (Humaira)'s part: voucher used on the booking */
           bv.code AS voucher_code, bv.original_amount AS voucher_original,
           bv.discount_amount AS voucher_discount
    FROM bookings b
    JOIN slots s ON s.id = b.slot_id
    JOIN parking_areas a ON a.id = s.area_id
    LEFT JOIN prebooking_details d ON d.booking_id = b.id
    LEFT JOIN booking_vouchers bv ON bv.booking_id = b.id  /* Member 2 (Humaira)'s part */
"""


def _legacy_fee(cursor, row: dict, user_id: int) -> dict | None:
    """Quote for a booking made by another feature (no stored fee): needs a
    registered vehicle with this plate and a configured rate, else None."""
    cursor.execute("""SELECT vehicle_type FROM vehicles WHERE plate_key = %s AND user_id = %s
                      AND approval_status = 'approved'""",
                   (plate_key(row["vehicle_plate"]), user_id))
    vehicle = cursor.fetchone()
    if vehicle is None:
        return None
    rate = lookup_rate(cursor, vehicle["vehicle_type"], row["slot_type"])
    if rate is None:
        return None
    fee = fee_breakdown(vehicle["vehicle_type"], row["slot_type"], rate,
                        row["start_at"], row["end_at"])
    # Member 2 (Humaira)'s part: take off the discount voucher put on this booking, if any.
    from backend.app.members.member_2 import booking_voucher_fee
    return booking_voucher_fee(cursor, row, fee)


def _view(cursor, row: dict, user_id: int) -> PrebookingOut:
    if row["has_details"] is not None:
        minutes = int((row["end_at"] - row["start_at"]).total_seconds() // 60)
        fee = {"vehicle_type": row["d_vehicle_type"], "slot_type": row["d_slot_type"],
               "duration_minutes": minutes, "billed_hours": int(row["billed_hours"]),
               "hourly_rate": float(row["hourly_rate"]), "amount": float(row["amount"]),
               "currency": CURRENCY}
    else:
        fee = _legacy_fee(cursor, row, user_id)
    waiting = (row["status"] == "pending"
               and (row["payment_status"] is None or row["payment_status"] == "unpaid"))
    return PrebookingOut(
        id=row["id"], status=row["status"], vehicle_plate=row["vehicle_plate"],
        slot_id=row["slot_id"], slot_code=row["slot_code"], area_name=row["area_name"],
        floor=row["floor"], slot_type=row["slot_type"],
        start_at=as_utc(row["start_at"]), end_at=as_utc(row["end_at"]),
        fee=FeeBreakdown(**fee) if fee else None,
        payment=PaymentInfo(status=row["payment_status"] or "unpaid", method=row["payment_method"],
                            reference=row["transaction_ref"], paid_at=as_utc(row["paid_at"])),
        payment_due_at=as_utc(payment_due_at(row["reserved_at"])) if waiting else None,
        payment_seconds_left=payment_seconds_left(row["reserved_at"], utcnow()) if waiting else None,
        # Member 2 (Humaira)'s part: the voucher used on this booking
        voucher=VoucherApplied(code=row["voucher_code"], original_amount=float(row["voucher_original"]),
                               discount_amount=float(row["voucher_discount"]))
        if row.get("voucher_code") else None,
    )


def _reject_vehicle_overlap(cursor, user_id: int, vehicle: dict,
                            start_at: datetime, end_at: datetime) -> None:
    """One vehicle cannot hold two bookings at the same time."""
    cursor.execute(f"""
        SELECT b.id FROM bookings b JOIN booking_owners o ON o.booking_id = b.id
        WHERE o.user_id = %s AND b.status IN ('pending', 'confirmed')
          AND b.start_at < %s AND b.end_at > %s AND {BOOKING_PLATE_KEY} = %s LIMIT 1
    """, (user_id, end_at, start_at, vehicle["plate_key"]))
    if cursor.fetchone():
        raise HTTPException(status_code=409,
                            detail=f"{vehicle['plate']} already has a booking in that time window.")


def _checked_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    start_at, end_at = normalize_datetime(start), normalize_datetime(end)
    validate_booking_window(start_at, end_at)
    validate_duration(start_at, end_at)
    return start_at, end_at


@prebook_router.get("/slots")
def free_slots(user: CurrentDriver,
               vehicle_id: int = Query(gt=0),
               start_at: datetime = Query(),
               end_at: datetime = Query(),
               area_id: int | None = Query(None, ge=1)) -> dict:
    """Free slots that fit the vehicle for the whole window, plus the fee quote."""
    start, end = _checked_window(start_at, end_at)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        expire_unpaid_prebookings(cursor)  # overdue unpaid bookings no longer hold slots
        db.commit()
        vehicle = _own_vehicle(cursor, vehicle_id, user["id"])
        slot_type = vehicle["vehicle_type"]
        _reject_vehicle_overlap(cursor, user["id"], vehicle, start, end)
        rate = require_rate(cursor, vehicle["vehicle_type"], slot_type)
        candidates = _free_candidates(cursor, SlotType(slot_type), start, end)
        if area_id:
            candidates = [c for c in candidates if int(c["area_id"]) == area_id]
        candidates.sort(key=lambda c: (c["area_name"], floor_level(c["floor"]), c["code"]))
        return {
            "vehicle": {"id": vehicle["id"], "plate": vehicle["plate"], "vehicle_type": slot_type},
            "quote": fee_breakdown(vehicle["vehicle_type"], slot_type, rate, start, end),
            "slots": [{"id": c["id"], "code": c["code"], "area_id": c["area_id"],
                       "area_name": c["area_name"], "address": c["address"],
                       "floor": c["floor"], "type": c["slot_type"]} for c in candidates],
        }
    finally:
        cursor.close()
        db.close()


@prebook_router.post("", response_model=PrebookingOut, status_code=201)
def create_prebooking(payload: PrebookRequest, user: CurrentDriver) -> PrebookingOut:
    start_at, end_at = _checked_window(payload.start_at, payload.end_at)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        expire_unpaid_prebookings(cursor)  # overdue unpaid bookings no longer hold slots
        db.commit()
        vehicle = _own_vehicle(cursor, payload.vehicle_id, user["id"])
        slot = lock_bookable_slot(cursor, payload.slot_id)
        if slot is None:
            raise HTTPException(status_code=404, detail="Active parking slot not found.")
        if slot["slot_type"] != vehicle["vehicle_type"]:
            raise HTTPException(status_code=422, detail=(
                f"This is a {slot['slot_type']} slot, but {vehicle['plate']} is registered "
                f"as a {vehicle['vehicle_type']}."))
        rate = require_rate(cursor, vehicle["vehicle_type"], slot["slot_type"])

        _reject_vehicle_overlap(cursor, user["id"], vehicle, start_at, end_at)
        if find_booking_conflict(cursor, slot["id"], start_at, end_at):
            raise booking_conflict_error(cursor, slot, start_at, end_at)

        fee = fee_breakdown(vehicle["vehicle_type"], slot["slot_type"], rate, start_at, end_at)


        # ---- Member 2's part: discount voucher ----
        voucher = None
        if payload.voucher_code and payload.voucher_code.strip():
            # Discount voucher, checked here on the server (active, not expired,
            # right vehicle type, this host's slot). The discounted fee is what is charged.
            from backend.app.members.member_2 import apply_voucher
            voucher = apply_voucher(cursor, payload.voucher_code, vehicle_type=vehicle["vehicle_type"],
                                    slot_id=slot["id"], amount=Decimal(str(fee["amount"])))
            fee["amount"] = float(voucher["amount"])
        # ---- end of Member 2's part ----


        now = utcnow()
        cursor.execute("""INSERT INTO bookings
                          (slot_id, vehicle_plate, start_at, end_at, status, created_at, updated_at)
                          VALUES (%s, %s, %s, %s, 'pending', %s, %s)""",
                       (slot["id"], vehicle["plate"], start_at, end_at, now, now))
        booking_id = cursor.lastrowid
        assign_booking_owner(db, booking_id, user["id"])
        cursor.execute("""INSERT INTO prebooking_details
                          (booking_id, vehicle_id, vehicle_type, slot_type, hourly_rate,
                           billed_hours, amount, created_at)
                          VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                       (booking_id, vehicle["id"], fee["vehicle_type"], fee["slot_type"],
                        fee["hourly_rate"], fee["billed_hours"], fee["amount"], now))
        if voucher:  # Member 2 (Humaira)'s part: save the voucher used on this booking
            from backend.app.members.member_2 import record_booking_voucher
            record_booking_voucher(cursor, booking_id, voucher)
            if voucher["amount"] == 0:  # the voucher covers the whole fee: nothing to pay
                mark_booking_paid(cursor, booking_id, "Voucher", f"VOUCHER-{voucher['code']}")
        db.commit()
        cursor.execute(VIEW_SELECT + " WHERE b.id = %s", (booking_id,))
        return _view(cursor, cursor.fetchone(), user["id"])
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@prebook_router.post("/{booking_id}/pay", response_model=PrebookingOut)
def pay_prebooking(booking_id: int, payload: PayRequest, user: CurrentDriver) -> PrebookingOut:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT b.id, b.slot_id, b.vehicle_plate, b.start_at, b.end_at, b.status,
                   b.created_at AS reserved_at, d.payment_status
            FROM bookings b JOIN booking_owners o ON o.booking_id = b.id
            LEFT JOIN prebooking_details d ON d.booking_id = b.id
            WHERE b.id = %s AND o.user_id = %s FOR UPDATE
        """, (booking_id, user["id"]))
        booking = cursor.fetchone()
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if booking["status"] == "confirmed":
            raise HTTPException(status_code=409, detail="This booking is already paid and confirmed.")
        overdue = (booking["reserved_at"] is not None
                   and booking["payment_status"] in (None, "unpaid")
                   and utcnow() >= payment_due_at(booking["reserved_at"]))
        if overdue:
            if booking["status"] == "pending":  # the background check has not run yet
                cursor.execute("""UPDATE bookings SET status = 'cancelled', updated_at = %s
                                  WHERE id = %s AND status = 'pending'""", (utcnow(), booking_id))
                db.commit()
            if booking["status"] in ("pending", "cancelled"):
                raise HTTPException(status_code=409, detail=EXPIRED_MESSAGE)
        if booking["status"] != "pending":
            raise HTTPException(status_code=409, detail="Only pending bookings can be paid.")
        if booking["start_at"] <= utcnow():
            raise HTTPException(status_code=409, detail=(
                "This booking's start time has passed, so it can no longer be paid. "
                "Please make a new booking."))
        if lock_bookable_slot(cursor, booking["slot_id"]) is None:
            raise HTTPException(status_code=409, detail=(
                "This booking's slot is no longer available (inactive or in maintenance)."))

        cursor.execute(VIEW_SELECT + " WHERE b.id = %s", (booking_id,))
        row = cursor.fetchone()
        if row["has_details"] is None:
            # Booked through another feature (no fee stored yet): price it now.
            fee = _legacy_fee(cursor, row, user["id"])
            if fee is None:
                raise HTTPException(status_code=409, detail=(
                    "Register this vehicle under My vehicles (and make sure the host has set "
                    "a rate) before paying for this booking."))
            cursor.execute("""SELECT id FROM vehicles WHERE plate_key = %s AND user_id = %s
                              AND approval_status = 'approved'""",
                           (plate_key(row["vehicle_plate"]), user["id"]))
            vehicle_id = cursor.fetchone()["id"]
            cursor.execute("""INSERT INTO prebooking_details
                              (booking_id, vehicle_id, vehicle_type, slot_type, hourly_rate,
                               billed_hours, amount, created_at)
                              VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                           (booking_id, vehicle_id, fee["vehicle_type"],
                            fee["slot_type"], fee["hourly_rate"], fee["billed_hours"],
                            fee["amount"], utcnow()))
            amount = Decimal(str(fee["amount"]))
        else:
            amount = Decimal(row["amount"])

        result = process_prepayment(booking_id=booking_id, amount=amount, method=payload.method)
        if not result.success:
            raise HTTPException(status_code=402, detail=(
                result.message or "The payment could not be verified. The booking stays pending."))
        mark_booking_paid(cursor, booking_id, payload.method, result.reference)
        db.commit()
        cursor.execute(VIEW_SELECT + " WHERE b.id = %s", (booking_id,))
        return _view(cursor, cursor.fetchone(), user["id"])
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@prebook_router.get("/mine")
def my_prebookings(user: CurrentDriver) -> dict:
    """My pending and confirmed bookings that have not ended yet."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        expire_unpaid_prebookings(cursor)
        db.commit()
        cursor.execute(VIEW_SELECT + """
            JOIN booking_owners o ON o.booking_id = b.id
            WHERE o.user_id = %s AND b.status IN ('pending', 'confirmed') AND b.end_at > %s
            ORDER BY b.start_at""", (user["id"], utcnow()))
        rows = list(cursor.fetchall())
        return {"bookings": [_view(cursor, row, user["id"]) for row in rows]}
    finally:
        cursor.close()
        db.close()

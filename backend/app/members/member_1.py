"""Nuzhat Tabassum Nora (23201263): Module 1 F1, Module 2 F1 and invoices / PDF receipts.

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

Invoice & PDF Receipt Generation (driver)
    After a payment is completed the system makes an invoice (receipt) for it with
    the invoice number, vehicle plate, slot, entry and exit time, parking fee,
    fines and payment method. Drivers see their past invoices, download any of them
    as a PDF, and each new receipt is emailed to the driver through the Gmail API.

    Driver
        GET  /api/v1/invoices                      my invoices, newest first (?q= invoice no. / plate / slot)
        GET  /api/v1/invoices/{invoice_no}         one invoice
        GET  /api/v1/invoices/{invoice_no}/pdf     the invoice as a PDF (?inline=true opens it in the browser)
        POST /api/v1/invoices/{invoice_no}/email   email the receipt to me again

    How invoices are made
        Every completed payment gets exactly one invoice: card / online payments the
        gateway confirmed, cash taken by an attendant, and pre-bookings paid through
        the simulated payment. Payments are recorded by several features, so rather
        than hooking into each of them, invoice_loop() (started in main.py) looks
        every few seconds for paid payments that have no invoice yet and makes
        them. The invoice routes run the same check for the signed-in driver
        first, so a new invoice is there the moment the driver opens the page.
        invoices.source_key is unique, so a payment can never get two invoices.

        The money (fee, voucher discount, fines, total, method) is copied onto the
        invoice when it is made, so it never changes afterwards. Entry and exit
        times are read from the parking session, so a pre-booking paid before the
        car arrives shows its booked window until it actually enters and leaves.

    PDF
        build_invoice_pdf() writes the PDF itself (PDF 1.4 with the built-in
        Helvetica fonts), so no extra library has to be installed.

    Gmail API (backend/.env; leave empty to switch email off; invoices still work)
        GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET   OAuth client from the Google Cloud console
        GMAIL_REFRESH_TOKEN                    refresh token of the sending account, issued for
                                               the scope https://www.googleapis.com/auth/gmail.send
        GMAIL_SENDER                           the sending Gmail address
        Sending a receipt: the refresh token is exchanged for a short-lived access
        token at https://oauth2.googleapis.com/token, then the message (receipt
        text + the PDF attached, as MIME, base64url-encoded) is posted to
        https://gmail.googleapis.com/gmail/v1/users/me/messages/send.
        Each receipt is tried up to 3 times. Payments that were already more than an
        hour old when their invoice was made (history from before this feature)
        are not emailed; the driver can still send any receipt with "Email me".

Payment note: process_prepayment() is a simulated gateway so the flow works
end to end in development. Member 4's SSLCommerz integration should replace
it, and call mark_booking_paid() from its payment-status callback.
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
import base64
import logging
import math
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from email.message import EmailMessage
from email.utils import formataddr
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from backend.app.database import assign_booking_owner, get_db, utcnow
from backend.app.members.common_auth import CurrentDriver, CurrentHost  # CurrentHost: moved from member_2.py
from backend.app.members.member_2 import floor_level, slot_takes, slot_types_text  # Member 2: multi-type slots
from backend.app.members.member_2_assign import _free_candidates  # Changed by Member 2 (Humaira): Member 2's code is now split into member_2_*.py files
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
    slot_type = row["slot_type"]
    rate = lookup_rate(cursor, vehicle["vehicle_type"], slot_type)
    if rate is None and vehicle["vehicle_type"] != slot_type:
        # Changed by Member 2 (Humaira): a slot can take several vehicle types, so a
        # Bike in a Car+Bike slot is charged as a Bike slot (the Bike rate).
        slot_type = vehicle["vehicle_type"]
        rate = lookup_rate(cursor, vehicle["vehicle_type"], slot_type)
    if rate is None:
        return None
    fee = fee_breakdown(vehicle["vehicle_type"], slot_type, rate,
                        row["start_at"], row["end_at"])
    # Member 2 (Humaira)'s part: take off the discount voucher put on this booking, if any.
    from backend.app.members.member_2_vouchers import booking_voucher_fee  # Member 2: moved to member_2_vouchers.py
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
        # Changed by Member 2 (Humaira): a slot can take several vehicle types
        # (e.g. Car and Bike); it is booked and charged as a slot of the vehicle's type.
        if not slot_takes(slot, vehicle["vehicle_type"]):
            raise HTTPException(status_code=422, detail=(
                f"This is a {slot_types_text(slot)} slot, but {vehicle['plate']} is registered "
                f"as a {vehicle['vehicle_type']}."))
        rate = require_rate(cursor, vehicle["vehicle_type"], vehicle["vehicle_type"])

        _reject_vehicle_overlap(cursor, user["id"], vehicle, start_at, end_at)
        if find_booking_conflict(cursor, slot["id"], start_at, end_at):
            raise booking_conflict_error(cursor, slot, start_at, end_at, vehicle["vehicle_type"])

        fee = fee_breakdown(vehicle["vehicle_type"], vehicle["vehicle_type"], rate, start_at, end_at)


        # ---- Member 2's part: discount voucher ----
        voucher = None
        if payload.voucher_code and payload.voucher_code.strip():
            # Discount voucher, checked here on the server (active, not expired,
            # right vehicle type, this host's slot). The discounted fee is what is charged.
            from backend.app.members.member_2_vouchers import apply_voucher  # Member 2: moved to member_2_vouchers.py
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
            from backend.app.members.member_2_vouchers import record_booking_voucher  # Member 2: moved to member_2_vouchers.py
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


# ===========================================================================
# Invoice & PDF Receipt Generation
# ===========================================================================

invoices_router = APIRouter(prefix="/api/v1/invoices", tags=["member 1: invoices"])

INVOICE_LOOP_SECONDS = 10
EMAIL_BACKFILL_LIMIT = timedelta(hours=1)   # older payments get an invoice but no email
EMAIL_MAX_ATTEMPTS = 3
EMAIL_RESEND_GAP = timedelta(seconds=60)    # "Email me" at most once a minute per invoice
LOCAL_TZ = timezone(timedelta(hours=6))     # receipts show Bangladesh time
INVOICE_NO_PATTERN = r"^INV-\d{8}-\d{5,}$"
KIND_LABEL = {"booking": "Pre-booking", "walkin": "Walk-in parking", "fine": "Overstay fine"}

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


def ensure_invoice_schema() -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""CREATE TABLE IF NOT EXISTS invoices (
            id INT AUTO_INCREMENT PRIMARY KEY, invoice_no VARCHAR(24) NULL UNIQUE,
            source_key VARCHAR(60) NOT NULL UNIQUE, user_id INT NOT NULL,
            kind VARCHAR(10) NOT NULL, ref_id INT NOT NULL,
            vehicle_plate VARCHAR(30) NULL, slot_code VARCHAR(40) NULL, floor VARCHAR(10) NULL,
            area_name VARCHAR(120) NULL, booked_start DATETIME NULL, booked_end DATETIME NULL,
            parking_fee DECIMAL(10,2) NOT NULL DEFAULT 0, discount DECIMAL(10,2) NOT NULL DEFAULT 0,
            voucher_code VARCHAR(20) NULL, fines DECIMAL(10,2) NOT NULL DEFAULT 0,
            total DECIMAL(10,2) NOT NULL, currency VARCHAR(3) NOT NULL DEFAULT 'BDT',
            method VARCHAR(20) NULL, reference VARCHAR(80) NULL,
            paid_at DATETIME NOT NULL, created_at DATETIME NOT NULL,
            email_status VARCHAR(16) NOT NULL DEFAULT 'pending',
            email_attempts INT NOT NULL DEFAULT 0, emailed_at DATETIME NULL,
            email_error VARCHAR(255) NULL,
            INDEX ix_invoices_user (user_id, paid_at), INDEX ix_invoices_email (email_status),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""")
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested)
# ---------------------------------------------------------------------------


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def invoice_number(invoice_id: int, paid_at: datetime) -> str:
    """INV-<paid date>-<id, at least 5 digits>, e.g. INV-20261213-00042."""
    return f"INV-{paid_at:%Y%m%d}-{invoice_id:05d}"


def invoice_amounts(kind: str, amount, voucher: dict | None = None) -> dict:
    """Split what was paid into the invoice lines.

    A pre-booking or walk-in payment is the parking fee (a pre-booking paid
    with a voucher shows the full fee and the discount); a fine payment is fines.
    """
    paid = money(amount)
    if kind == "fine":
        return {"parking_fee": money(0), "discount": money(0), "fines": paid, "total": paid}
    if voucher:
        return {"parking_fee": money(voucher["original_amount"]),
                "discount": money(voucher["discount_amount"]), "fines": money(0), "total": paid}
    return {"parking_fee": paid, "discount": money(0), "fines": money(0), "total": paid}


def email_status_for_new(paid_at: datetime, now: datetime) -> str:
    """Email a receipt for a payment just made; old history only gets an invoice."""
    return "pending" if paid_at >= now - EMAIL_BACKFILL_LIMIT else "skipped"


def fmt_money(value, currency: str = CURRENCY) -> str:
    return f"{currency} {money(value):,.2f}"


def fmt_local(value: datetime | None) -> str:
    if value is None:
        return "-"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(LOCAL_TZ).strftime("%d %b %Y, %I:%M %p")


# ---------------------------------------------------------------------------
# Making invoices for completed payments
# ---------------------------------------------------------------------------

# Paid payments with no invoice yet. Payments made through Member 4's payment
# table, and the older pre-booking / fine payments that live only on their own
# rows (the simulated payment), the same way the Payments page lists them.
NEW_PAYMENTS = """
    SELECT p.tran_id AS source_key, p.user_id, p.kind, p.ref_id, p.amount, p.method,
           COALESCE(p.bank_tran_id, p.tran_id) AS reference,
           COALESCE(p.paid_at, p.updated_at) AS paid_at
    FROM payments p
    WHERE p.status = 'paid' AND p.user_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM invoices i WHERE i.source_key = p.tran_id)
"""
NEW_BOOKING_PAYMENTS = """
    SELECT CONCAT('B-', b.id) AS source_key, o.user_id, 'booking' AS kind, b.id AS ref_id,
           d.amount, d.payment_method AS method, d.transaction_ref AS reference, d.paid_at
    FROM bookings b JOIN booking_owners o ON o.booking_id = b.id
    JOIN prebooking_details d ON d.booking_id = b.id
    WHERE d.payment_status = 'paid' AND d.paid_at IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'booking' AND p.ref_id = b.id
                      AND p.status IN ('paid', 'refund_due'))
      AND NOT EXISTS (SELECT 1 FROM invoices i WHERE i.source_key = CONCAT('B-', b.id))
"""
NEW_FINE_PAYMENTS = """
    SELECT CONCAT('F-', x.id) AS source_key, x.user_id, 'fine' AS kind, x.id AS ref_id,
           x.amount, x.payment_method AS method, x.transaction_ref AS reference, x.paid_at
    FROM violations x
    WHERE x.status = 'paid' AND x.user_id IS NOT NULL AND x.paid_at IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'fine' AND p.ref_id = x.id
                      AND p.status IN ('paid', 'refund_due'))
      AND NOT EXISTS (SELECT 1 FROM invoices i WHERE i.source_key = CONCAT('F-', x.id))
"""


def _what_was_paid_for(cursor, kind: str, ref_id: int) -> dict:
    """Plate, slot and booked window of the booking / walk-in / fine that was paid."""
    if kind == "booking":
        cursor.execute("""
            SELECT b.vehicle_plate, b.start_at AS booked_start, b.end_at AS booked_end,
                   s.code AS slot_code, s.floor, a.name AS area_name,
                   bv.original_amount, bv.discount_amount, bv.code AS voucher_code
            FROM bookings b JOIN slots s ON s.id = b.slot_id
            JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN booking_vouchers bv ON bv.booking_id = b.id
            WHERE b.id = %s""", (ref_id,))
    elif kind == "walkin":
        cursor.execute("""
            SELECT w.vehicle_plate, NULL AS booked_start, NULL AS booked_end,
                   s.code AS slot_code, s.floor, a.name AS area_name
            FROM parking_sessions w JOIN slots s ON s.id = w.slot_id
            JOIN parking_areas a ON a.id = s.area_id
            WHERE w.id = %s""", (ref_id,))
    else:
        cursor.execute("""
            SELECT x.vehicle_plate, NULL AS booked_start, x.booking_end AS booked_end,
                   s.code AS slot_code, s.floor, a.name AS area_name
            FROM violations x JOIN slots s ON s.id = x.slot_id
            JOIN parking_areas a ON a.id = s.area_id
            WHERE x.id = %s""", (ref_id,))
    return cursor.fetchone() or {}


def create_missing_invoices(cursor, user_id: int | None = None) -> int:
    """Make an invoice for every paid payment that has none. Returns how many were made."""
    now = utcnow()
    only_user = " AND {col} = %s" if user_id is not None else ""
    params = (user_id,) if user_id is not None else ()
    rows = []
    for sql, col in ((NEW_PAYMENTS, "p.user_id"), (NEW_BOOKING_PAYMENTS, "o.user_id"),
                     (NEW_FINE_PAYMENTS, "x.user_id")):
        cursor.execute(sql + only_user.format(col=col), params)
        rows += list(cursor.fetchall())

    made = 0
    for row in rows:
        paid_for = _what_was_paid_for(cursor, row["kind"], row["ref_id"])
        voucher = paid_for if paid_for.get("voucher_code") else None
        lines = invoice_amounts(row["kind"], row["amount"], voucher)
        paid_at = row["paid_at"] or now
        cursor.execute("""
            INSERT IGNORE INTO invoices
                (source_key, user_id, kind, ref_id, vehicle_plate, slot_code, floor, area_name,
                 booked_start, booked_end, parking_fee, discount, voucher_code, fines, total,
                 currency, method, reference, paid_at, created_at, email_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (row["source_key"], row["user_id"], row["kind"], row["ref_id"],
             paid_for.get("vehicle_plate"), paid_for.get("slot_code"), paid_for.get("floor"),
             paid_for.get("area_name"), paid_for.get("booked_start"), paid_for.get("booked_end"),
             lines["parking_fee"], lines["discount"], voucher["voucher_code"] if voucher else None,
             lines["fines"], lines["total"], CURRENCY, row["method"],
             (row["reference"] or "")[:80] or None, paid_at, now, email_status_for_new(paid_at, now)))
        if cursor.rowcount == 1:
            new_id = cursor.lastrowid
            cursor.execute("UPDATE invoices SET invoice_no = %s WHERE id = %s",
                           (invoice_number(new_id, paid_at), new_id))
            made += 1
    return made


# Entry / exit come from the parking session the payment belongs to.
INVOICE_SELECT = """
    SELECT i.*, u.full_name, u.email, ps.entry_at, ps.exit_at
    FROM invoices i
    JOIN users u ON u.id = i.user_id
    LEFT JOIN violations vx ON vx.id = i.ref_id AND i.kind = 'fine'
    LEFT JOIN (SELECT booking_id, MAX(id) AS last_session_id
               FROM parking_sessions GROUP BY booking_id) sb
           ON sb.booking_id = i.ref_id AND i.kind NOT IN ('walkin', 'fine')
    LEFT JOIN parking_sessions ps ON ps.id = CASE i.kind
        WHEN 'walkin' THEN i.ref_id
        WHEN 'fine' THEN vx.session_id
        ELSE sb.last_session_id END
"""


def invoice_out(r: dict) -> dict:
    return {
        "invoice_no": r["invoice_no"], "kind": r["kind"],
        "for": f"{KIND_LABEL.get(r['kind'], r['kind'])} #{r['ref_id']}",
        "billed_to": {"name": r["full_name"], "email": r["email"]},
        "vehicle_plate": r["vehicle_plate"],
        "slot": {"code": r["slot_code"], "floor": r["floor"], "area": r["area_name"]},
        "entry_at": as_utc(r["entry_at"]), "exit_at": as_utc(r["exit_at"]),
        "booked_start": as_utc(r["booked_start"]), "booked_end": as_utc(r["booked_end"]),
        "parking_fee": float(r["parking_fee"]), "discount": float(r["discount"]),
        "voucher_code": r["voucher_code"], "fines": float(r["fines"]), "total": float(r["total"]),
        "currency": r["currency"], "method": r["method"] or "-", "reference": r["reference"],
        "paid_at": as_utc(r["paid_at"]), "issued_at": as_utc(r["created_at"]),
        "email": {"status": r["email_status"], "sent_at": as_utc(r["emailed_at"])},
    }


def _sync_invoices_now() -> int:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        made = create_missing_invoices(cursor)
        db.commit()
        return made
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# PDF (written directly; PDF 1.4, built-in Helvetica fonts)
# ---------------------------------------------------------------------------

# Glyph widths (1/1000 em) of Helvetica and Helvetica-Bold for characters 32-126,
# used to right-align amounts. Other characters count as 556.
_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
         556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
         1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
         667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
         333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
         556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]
_HELV_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
              556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
              975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
              667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
              333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
              611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584]


def text_width(text: str, size: float, bold: bool = False) -> float:
    table = _HELV_BOLD if bold else _HELV
    return sum(table[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in text) * size / 1000


def pdf_string(text: str) -> bytes:
    """A PDF literal string in WinAnsi encoding; characters it lacks become '?'."""
    raw = str(text).replace("\r", " ").replace("\n", " ").encode("cp1252", errors="replace")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


class _Canvas:
    """Collects drawing operations for one A4 page (595 x 842 points, origin bottom-left)."""

    def __init__(self) -> None:
        self.ops: list[bytes] = []

    def rect(self, x, y, w, h, rgb) -> None:
        self.ops.append(b"%.3f %.3f %.3f rg %.2f %.2f %.2f %.2f re f" % (*rgb, x, y, w, h))

    def line(self, x1, y1, x2, y2, rgb=(0.85, 0.85, 0.82), width=0.8) -> None:
        self.ops.append(b"%.3f %.3f %.3f RG %.2f w %.2f %.2f m %.2f %.2f l S"
                        % (*rgb, width, x1, y1, x2, y2))

    def text(self, x, y, text, size=10, bold=False, rgb=(0.08, 0.16, 0.12), align="left") -> None:
        text = str(text)
        if align == "right":
            x -= text_width(text, size, bold)
        font = b"/F2" if bold else b"/F1"
        self.ops.append(b"BT %b %.1f Tf %.3f %.3f %.3f rg %.2f %.2f Td %b Tj ET"
                        % (font, size, *rgb, x, y, pdf_string(text)))

    def content(self) -> bytes:
        return b"\n".join(self.ops)


def _pdf_file(content: bytes, title: str) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Title " + pdf_string(title) + b" /Producer (ParkingLagbe) >>",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, len(objects), xref))
    return bytes(out)


DEEP = (0.078, 0.157, 0.122)     # #14281f
GREEN = (0.122, 0.478, 0.302)    # #1f7a4d
LIME = (0.851, 1.0, 0.353)       # #d9ff5a
MUTED = (0.30, 0.37, 0.33)
PANEL = (0.949, 0.949, 0.925)    # #f2f2ec


def build_invoice_pdf(inv: dict) -> bytes:
    """The receipt as a one-page A4 PDF. `inv` is a row from INVOICE_SELECT."""
    c = _Canvas()
    left, right = 50, 545
    currency = inv.get("currency") or CURRENCY

    # Header band
    c.rect(0, 762, 595, 80, DEEP)
    c.rect(left, 789, 26, 26, LIME)
    c.text(left + 8, 796, "P", 16, bold=True, rgb=DEEP)
    c.text(left + 36, 796, "ParkingLagbe?", 20, bold=True, rgb=(1, 1, 1))
    c.text(right, 806, "PAYMENT RECEIPT", 11, bold=True, rgb=LIME, align="right")
    c.text(right, 790, "Invoice " + (inv.get("invoice_no") or ""), 10, rgb=(1, 1, 1), align="right")

    # Invoice facts and the driver
    y = 728
    c.text(left, y, "BILLED TO", 8, bold=True, rgb=MUTED)
    c.text(330, y, "INVOICE NO.", 8, bold=True, rgb=MUTED)
    c.text(450, y, "STATUS", 8, bold=True, rgb=MUTED)
    c.text(left, y - 16, inv.get("full_name") or "", 12, bold=True)
    c.text(left, y - 31, inv.get("email") or "", 10, rgb=MUTED)
    c.text(330, y - 16, inv.get("invoice_no") or "", 11, bold=True)
    c.rect(450, y - 21, 44, 16, LIME)
    c.text(457, y - 16, "PAID", 10, bold=True, rgb=DEEP)
    c.text(330, y - 31, "Issued " + fmt_local(inv.get("created_at")), 9, rgb=MUTED)

    # Parking details
    y = 650
    c.text(left, y, "PARKING DETAILS", 9, bold=True, rgb=GREEN)
    c.line(left, y - 6, right, y - 6, GREEN, 1)
    slot = inv.get("slot_code") or "-"
    if inv.get("floor"):
        slot += f"  (floor {inv['floor']})"
    if inv.get("area_name"):
        slot += f"  -  {inv['area_name']}"
    rows = [("Paid for", f"{KIND_LABEL.get(inv.get('kind'), inv.get('kind'))} #{inv.get('ref_id')}"),
            ("Vehicle plate", inv.get("vehicle_plate") or "-"),
            ("Slot", slot),
            ("Entry time", fmt_local(inv.get("entry_at")) if inv.get("entry_at") else "Not entered yet"),
            ("Exit time", fmt_local(inv.get("exit_at")) if inv.get("exit_at") else "Not exited yet")]
    if inv.get("booked_start") and inv.get("booked_end"):
        rows.append(("Booked window",
                     f"{fmt_local(inv['booked_start'])}  to  {fmt_local(inv['booked_end'])}"))
    elif inv.get("kind") == "fine" and inv.get("booked_end"):
        rows.append(("Allowed until", fmt_local(inv["booked_end"])))
    y -= 26
    for label, value in rows:
        c.text(left, y, label, 10, rgb=MUTED)
        c.text(170, y, value, 10, bold=True)
        y -= 20

    # Charges
    y -= 14
    c.text(left, y, "CHARGES", 9, bold=True, rgb=GREEN)
    c.line(left, y - 6, right, y - 6, GREEN, 1)
    y -= 26
    charges = [("Parking fee", fmt_money(inv.get("parking_fee"), currency))]
    if money(inv.get("discount")) > 0:
        code = f" ({inv['voucher_code']})" if inv.get("voucher_code") else ""
        charges.append((f"Voucher discount{code}", "- " + fmt_money(inv.get("discount"), currency)))
    charges.append(("Fines", fmt_money(inv.get("fines"), currency)))
    for label, value in charges:
        c.text(left, y, label, 10)
        c.text(right, y, value, 10, align="right")
        c.line(left, y - 8, right, y - 8)
        y -= 24
    c.rect(left, y - 12, right - left, 30, PANEL)
    c.text(left + 10, y, "Total paid", 12, bold=True)
    c.text(right - 10, y, fmt_money(inv.get("total"), currency), 13, bold=True, align="right")

    # Payment
    y -= 50
    c.text(left, y, "PAYMENT", 9, bold=True, rgb=GREEN)
    c.line(left, y - 6, right, y - 6, GREEN, 1)
    y -= 26
    for label, value in (("Payment method", inv.get("method") or "-"),
                         ("Transaction ref.", inv.get("reference") or "-"),
                         ("Paid at", fmt_local(inv.get("paid_at")))):
        c.text(left, y, label, 10, rgb=MUTED)
        c.text(170, y, value, 10, bold=True)
        y -= 20

    # Footer
    c.line(left, 86, right, 86)
    c.text(left, 68, "Thank you for parking with ParkingLagbe?", 10, bold=True)
    c.text(left, 53, "This receipt was generated automatically after your payment was completed. "
                     "Times are Bangladesh time (UTC+6).", 8, rgb=MUTED)
    return _pdf_file(c.content(), f"ParkingLagbe receipt {inv.get('invoice_no') or ''}")


# ---------------------------------------------------------------------------
# Gmail API
# ---------------------------------------------------------------------------

_token_lock = threading.Lock()
_token_cache: dict = {"value": None, "expires": 0.0}


def gmail_config() -> dict | None:
    cfg = {key: os.getenv(key, "").strip() for key in
           ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN", "GMAIL_SENDER")}
    if all(cfg.values()):
        cfg["MODE"] = "api"          # Gmail API with OAuth
        return cfg
    sender = os.getenv("GMAIL_SENDER", "").strip()
    password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if sender and password:          # simple route: Gmail App Password over SMTP
        return {"MODE": "smtp", "GMAIL_SENDER": sender, "GMAIL_APP_PASSWORD": password}
    return None


def _smtp_send(cfg: dict, message: EmailMessage) -> str:
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30,
                              context=ssl.create_default_context()) as server:
            server.login(cfg["GMAIL_SENDER"], cfg["GMAIL_APP_PASSWORD"])
            server.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("Gmail rejected the sender address or app password.") from None
    return ""


def gmail_access_token(cfg: dict) -> str:
    """Exchange the refresh token for an access token (cached until just before it expires)."""
    with _token_lock:
        if _token_cache["value"] and time.monotonic() < _token_cache["expires"]:
            return _token_cache["value"]
        response = httpx.post(GOOGLE_TOKEN_URL, timeout=20, data={
            "client_id": cfg["GMAIL_CLIENT_ID"], "client_secret": cfg["GMAIL_CLIENT_SECRET"],
            "refresh_token": cfg["GMAIL_REFRESH_TOKEN"], "grant_type": "refresh_token"})
        if response.status_code != 200:
            raise RuntimeError(f"Google sign-in for Gmail failed (HTTP {response.status_code}).")
        data = response.json()
        _token_cache["value"] = data["access_token"]
        _token_cache["expires"] = time.monotonic() + int(data.get("expires_in", 3600)) - 120
        return _token_cache["value"]


def build_receipt_email(inv: dict, pdf: bytes, sender: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = formataddr(("ParkingLagbe?", sender))
    message["To"] = formataddr((inv.get("full_name") or "", inv["email"]))
    message["Subject"] = f"Your ParkingLagbe receipt {inv['invoice_no']}"
    message.set_content("\n".join([
        f"Hi {inv.get('full_name') or 'there'},",
        "",
        "Thank you, your payment is complete. Your receipt is attached as a PDF.",
        "",
        f"Invoice:        {inv['invoice_no']}",
        f"Paid for:       {KIND_LABEL.get(inv['kind'], inv['kind'])} #{inv['ref_id']}",
        f"Vehicle plate:  {inv.get('vehicle_plate') or '-'}",
        f"Slot:           {inv.get('slot_code') or '-'}" + (f" ({inv['area_name']})" if inv.get("area_name") else ""),
        f"Total paid:     {fmt_money(inv['total'], inv.get('currency') or CURRENCY)}",
        f"Payment method: {inv.get('method') or '-'}",
        f"Paid at:        {fmt_local(inv.get('paid_at'))} (Bangladesh time)",
        "",
        "You can see all your invoices any time under Invoices in the ParkingLagbe app.",
        "",
        "ParkingLagbe?",
    ]))
    message.add_attachment(pdf, maintype="application", subtype="pdf",
                           filename=f"{inv['invoice_no']}.pdf")
    return message


def gmail_send(cfg: dict, message: EmailMessage) -> str:
    """Send through the Gmail API. Returns Gmail's message id."""
    if cfg.get("MODE") == "smtp":
            return _smtp_send(cfg, message)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    token = gmail_access_token(cfg)
    response = httpx.post(GMAIL_SEND_URL, timeout=30, json={"raw": raw},
                          headers={"Authorization": f"Bearer {token}"})
    if response.status_code == 401:  # token revoked or expired early: get a new one once
        _token_cache["value"] = None
        token = gmail_access_token(cfg)
        response = httpx.post(GMAIL_SEND_URL, timeout=30, json={"raw": raw},
                              headers={"Authorization": f"Bearer {token}"})
    if response.status_code != 200:
        raise RuntimeError(f"Gmail did not accept the message (HTTP {response.status_code}).")
    return response.json().get("id", "")

    

def _email_one(cursor, invoice_id: int, cfg: dict) -> tuple[bool, str | None]:
    """Send one receipt and record the result. The row must already be claimed."""
    cursor.execute(INVOICE_SELECT + " WHERE i.id = %s", (invoice_id,))
    inv = cursor.fetchone()
    try:
        gmail_send(cfg, build_receipt_email(inv, build_invoice_pdf(inv), cfg["GMAIL_SENDER"]))
    except Exception as exc:  # network trouble or Gmail refused: keep the reason, retry later
        error = str(exc)[:255]
        attempts = inv["email_attempts"] + 1
        cursor.execute("""UPDATE invoices SET email_status = %s, email_attempts = %s, email_error = %s
                          WHERE id = %s""",
                       ("failed" if attempts >= EMAIL_MAX_ATTEMPTS else "pending", attempts, error,
                        invoice_id))
        return False, error
    cursor.execute("""UPDATE invoices SET email_status = 'sent', email_attempts = email_attempts + 1,
                      emailed_at = %s, email_error = NULL WHERE id = %s""", (utcnow(), invoice_id))
    return True, None


def _send_pending_now() -> int:
    cfg = gmail_config()
    if cfg is None:
        return 0
    db = get_db()
    cursor = db.cursor(dictionary=True)
    sent = 0
    try:
        cursor.execute("""SELECT id FROM invoices WHERE email_status = 'pending' AND created_at >= %s
                          ORDER BY id LIMIT 10""", (utcnow() - timedelta(days=1),))
        for row in list(cursor.fetchall()):
            # Claim the row first, so two server processes never send the same receipt.
            cursor.execute("""UPDATE invoices SET email_status = 'sending'
                              WHERE id = %s AND email_status = 'pending'""", (row["id"],))
            db.commit()
            if cursor.rowcount != 1:
                continue
            ok, error = _email_one(cursor, row["id"], cfg)
            db.commit()
            if ok:
                sent += 1
            else:
                logger.warning("Receipt email for invoice %s failed: %s", row["id"], error)
        return sent
    finally:
        cursor.close()
        db.close()


async def invoice_loop(interval: float = INVOICE_LOOP_SECONDS) -> None:
    """Background task (started in main.py): invoices for new payments, then their emails."""
    while True:
        try:
            made = await asyncio.to_thread(_sync_invoices_now)
            if made:
                logger.info("Made %s new invoice(s).", made)
            await asyncio.to_thread(_send_pending_now)
        except Exception:  # keep running if the database or Gmail is briefly unreachable
            logger.exception("Could not make or email invoices")
        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# Driver routes
# ---------------------------------------------------------------------------

InvoiceNo = Annotated[str, Path(pattern=INVOICE_NO_PATTERN, max_length=24)]


def _my_invoice(cursor, invoice_no: str, user_id: int) -> dict:
    cursor.execute(INVOICE_SELECT + " WHERE i.invoice_no = %s AND i.user_id = %s",
                   (invoice_no, user_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Invoice not found.")
    return row


def _synced_cursor(db, user_id: int):
    """A cursor after making any invoices this driver is still missing."""
    cursor = db.cursor(dictionary=True)
    create_missing_invoices(cursor, user_id)
    db.commit()
    return cursor


@invoices_router.get("")
def my_invoices(user: CurrentDriver, q: str | None = Query(None, max_length=60)) -> dict:
    db = get_db()
    cursor = _synced_cursor(db, user["id"])
    try:
        sql, params = INVOICE_SELECT + " WHERE i.user_id = %s", [user["id"]]
        if q and q.strip():
            like = f"%{q.strip()}%"
            sql += " AND (i.invoice_no LIKE %s OR i.vehicle_plate LIKE %s OR i.slot_code LIKE %s)"
            params += [like, like, like]
        cursor.execute(sql + " ORDER BY i.paid_at DESC, i.id DESC", tuple(params))
        invoices = [invoice_out(r) for r in cursor.fetchall()]
        return {"invoices": invoices, "email_enabled": gmail_config() is not None,
                "summary": {"count": len(invoices), "currency": CURRENCY,
                            "total_paid": float(sum(money(i["total"]) for i in invoices))}}
    finally:
        cursor.close()
        db.close()


@invoices_router.get("/{invoice_no}")
def one_invoice(user: CurrentDriver, invoice_no: InvoiceNo) -> dict:
    db = get_db()
    cursor = _synced_cursor(db, user["id"])
    try:
        return {"invoice": invoice_out(_my_invoice(cursor, invoice_no, user["id"])),
                "email_enabled": gmail_config() is not None}
    finally:
        cursor.close()
        db.close()


@invoices_router.get("/{invoice_no}/pdf")
def invoice_pdf(user: CurrentDriver, invoice_no: InvoiceNo,
                inline: bool = Query(False)) -> Response:
    db = get_db()
    cursor = _synced_cursor(db, user["id"])
    try:
        pdf = build_invoice_pdf(_my_invoice(cursor, invoice_no, user["id"]))
    finally:
        cursor.close()
        db.close()
    disposition = "inline" if inline else "attachment"
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'{disposition}; filename="{invoice_no}.pdf"',
        "Cache-Control": "no-store"})


@invoices_router.post("/{invoice_no}/email")
def email_invoice(user: CurrentDriver, invoice_no: InvoiceNo) -> dict:
    cfg = gmail_config()
    if cfg is None:
        raise HTTPException(status_code=503, detail=(
            "Email receipts are not set up on this server yet (Gmail API settings are missing). "
            "You can still download the PDF."))
    db = get_db()
    cursor = _synced_cursor(db, user["id"])
    try:
        inv = _my_invoice(cursor, invoice_no, user["id"])
        if inv["email_status"] == "sending":
            raise HTTPException(status_code=409, detail="This receipt is being emailed right now.")
        if inv["emailed_at"] and utcnow() - inv["emailed_at"] < EMAIL_RESEND_GAP:
            raise HTTPException(status_code=429, detail="This receipt was just emailed. Try again in a minute.")
        cursor.execute("UPDATE invoices SET email_status = 'sending', email_attempts = 0 WHERE id = %s",
                       (inv["id"],))
        db.commit()
        ok, _ = _email_one(cursor, inv["id"], cfg)
        db.commit()
        if not ok:
            raise HTTPException(status_code=502, detail="The email could not be sent right now. Please try again later.")
        return {"sent_to": inv["email"], "invoice": invoice_out(_my_invoice(cursor, invoice_no, user["id"]))}
    finally:
        cursor.close()
        db.close()

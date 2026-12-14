"""Md Mursalin Biswas Shishir (23201568): Module 1 F4, Module 2 F4 and Module 3 F4.

Module 1 F4 - Vehicle Parking History (driver)
    GET  /api/v1/history/vehicles                  my vehicles with a short summary each
    GET  /api/v1/history/vehicles/{id}             one vehicle's timeline: bookings, parking
                                                   sessions (entry/exit), fines and payments.
                                                   Optional ?date_from=&date_to= (ISO datetimes)

Module 2 F4 - Ratings & Reviews + Support Tickets (driver and host)
    GET  /api/v1/reviews/mine                      finished parkings I can still rate, reviews I
                                                   gave, reviews I received, my average
    POST /api/v1/reviews                           rate a finished parking (1-5 stars + text)
    PUT  /api/v1/reviews/{id}                      edit my own review (no replies exist)
    GET  /api/v1/reviews/slots                     average host rating per slot, for the
                                                   availability and booking screens
    GET  /api/v1/support/sessions                  my completed parkings a ticket can be about
    GET  /api/v1/support/mine                      tickets I opened
    POST /api/v1/support                           open a ticket about one completed parking
    GET  /api/v1/support/{id}                      a ticket with its conversation (owner or admin)
    POST /api/v1/support/{id}/messages             add a message (owner while not closed; admin)
    GET  /api/v1/support/inbox                     admin: every ticket (?status=&q=) + counts
    PATCH /api/v1/support/{id}                     admin: set status (+ optional reply)

    A parking is finished when the attendant (with Abrar's plate reader)
    records the vehicle's exit; until then it is still running. After that
    each side rates the other once (driver -> host, host -> driver) and can
    edit the review later. Every ticket, from drivers and hosts, goes to the
    system admin. Status: open, in_review, resolved, rejected.

Module 3 F4 - Fine Calculation & Violation Tracking
    GET  /api/v1/fines                             driver: my fines (?status=)
    POST /api/v1/fines/{id}/pay                    driver: pay a pending fine (Card / Online)
    GET  /api/v1/host/fines                        host: violations on my slots + fine settings
    PUT  /api/v1/host/fines/settings               host: fine rate per hour + grace minutes
    POST /api/v1/host/fines/{id}/waive             host: waive a pending fine with a reason

    When the attendant records the exit of a booked vehicle after its booking
    ended, the overstay is turned into a violation:
        chargeable minutes = overstay minutes - host's grace minutes
        fine = host's fine rate per hour x chargeable hours (rounded up)
    sync_fines() creates these records. It runs in a background loop (started
    in main.py) and again before every fine/history read, so it never depends
    on changes to the attendant's exit route. Status: pending, paid, waived.

Payment note: process_fine_payment() is simulated like Member 1's pre-payment;
the SSLCommerz sandbox (Module 4) should replace it.
"""

from __future__ import annotations

import asyncio
import logging
import math
import secrets
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import CurrentDriver, require_roles
from backend.app.members.member_1 import CURRENCY, as_utc
from backend.app.members.member_2 import CurrentHost
from backend.app.members.member_3 import normalize_datetime

logger = logging.getLogger(__name__)

history_router = APIRouter(prefix="/api/v1/history", tags=["member 4: parking history"])
reviews_router = APIRouter(prefix="/api/v1/reviews", tags=["member 4: ratings & reviews"])
support_router = APIRouter(prefix="/api/v1/support", tags=["member 4: support tickets"])
fines_router = APIRouter(prefix="/api/v1/fines", tags=["member 4: fines"])
host_fines_router = APIRouter(prefix="/api/v1/host/fines", tags=["member 4: fines"])

DEFAULT_FINE_PER_HOUR = Decimal("50.00")
DEFAULT_GRACE_MINUTES = 10
FINE_SYNC_SECONDS = 30
TICKET_STATUSES = ("open", "in_review", "resolved", "rejected")
TICKET_CATEGORIES = ("Wrong plate recognition", "Incorrect charge", "Fine dispute",
                     "Misuse of a slot", "Other")

# SQL twins of member_1.plate_key() for the plate columns we join on.
SESSION_PLATE_KEY = "REPLACE(REPLACE(UPPER(p.vehicle_plate), ' ', ''), '-', '')"
BOOKING_PLATE_KEY = "REPLACE(REPLACE(UPPER(b.vehicle_plate), ' ', ''), '-', '')"

CurrentDriverOrHost = Annotated[dict, Depends(require_roles("driver", "host"))]
CurrentSupportUser = Annotated[dict, Depends(require_roles("driver", "host", "admin"))]
CurrentResolver = Annotated[dict, Depends(require_roles("host", "admin"))]


# ---------------------------------------------------------------------------
# Schema (idempotent, called on startup)
# ---------------------------------------------------------------------------


def ensure_member_4_schema() -> None:
    statements = (
        """CREATE TABLE IF NOT EXISTS fine_settings (
            host_id INT PRIMARY KEY, fine_per_hour DECIMAL(10,2) NOT NULL,
            grace_minutes INT NOT NULL DEFAULT 0, updated_at DATETIME NOT NULL,
            FOREIGN KEY (host_id) REFERENCES users(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS violations (
            id INT AUTO_INCREMENT PRIMARY KEY, session_id INT NOT NULL UNIQUE,
            booking_id INT NULL, slot_id INT NOT NULL, host_id INT NULL, user_id INT NULL,
            vehicle_plate VARCHAR(30) NOT NULL, plate_key VARCHAR(30) NOT NULL,
            booking_end DATETIME NOT NULL, exit_at DATETIME NOT NULL,
            overstay_minutes INT NOT NULL, grace_minutes INT NOT NULL,
            billed_hours INT NOT NULL, fine_per_hour DECIMAL(10,2) NOT NULL,
            amount DECIMAL(10,2) NOT NULL,
            status VARCHAR(10) NOT NULL DEFAULT 'pending',
            payment_method VARCHAR(20) NULL, transaction_ref VARCHAR(60) NULL, paid_at DATETIME NULL,
            waive_reason VARCHAR(300) NULL, waived_by INT NULL, waived_at DATETIME NULL,
            created_at DATETIME NOT NULL,
            INDEX ix_violations_user (user_id, status), INDEX ix_violations_host (host_id, status),
            INDEX ix_violations_plate (plate_key),
            FOREIGN KEY (session_id) REFERENCES parking_sessions(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS reviews (
            id INT AUTO_INCREMENT PRIMARY KEY, session_id INT NOT NULL,
            reviewer_id INT NOT NULL, reviewee_id INT NOT NULL,
            direction VARCHAR(20) NOT NULL, rating TINYINT NOT NULL, comment VARCHAR(1000) NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
            UNIQUE KEY ux_reviews_once (session_id, reviewer_id),
            INDEX ix_reviews_reviewee (reviewee_id),
            FOREIGN KEY (session_id) REFERENCES parking_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (reviewer_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (reviewee_id) REFERENCES users(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS support_tickets (
            id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL, user_role VARCHAR(20) NOT NULL,
            category VARCHAR(40) NOT NULL, subject VARCHAR(150) NOT NULL,
            description VARCHAR(2000) NOT NULL, session_id INT NULL, host_id INT NULL,
            status VARCHAR(12) NOT NULL DEFAULT 'open', response VARCHAR(2000) NULL,
            responded_by INT NULL, responded_at DATETIME NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
            INDEX ix_tickets_user (user_id), INDEX ix_tickets_host (host_id, status),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (session_id) REFERENCES parking_sessions(id) ON DELETE SET NULL)""",
    )
    db = get_db()
    cursor = db.cursor()
    try:
        for statement in statements:
            cursor.execute(statement)
        # Ratings: one per finished parking (an entry the attendant / plate reader
        # closed with an exit) and per side. `ratings` replaces the first `reviews`
        # table; its rows are copied over (INSERT IGNORE keeps this idempotent).
        cursor.execute("""CREATE TABLE IF NOT EXISTS ratings (
            id INT AUTO_INCREMENT PRIMARY KEY, booking_id INT NULL, session_id INT NULL,
            reviewer_id INT NOT NULL, reviewee_id INT NOT NULL,
            direction VARCHAR(20) NOT NULL, rating TINYINT NOT NULL, comment VARCHAR(1000) NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
            UNIQUE KEY ux_ratings_session (session_id, reviewer_id),
            INDEX ix_ratings_reviewee (reviewee_id), INDEX ix_ratings_reviewer (reviewer_id))""")
        if _has_index(cursor, "ratings", "ux_ratings_booking"):  # earlier draft keyed by booking
            cursor.execute("ALTER TABLE ratings DROP INDEX ux_ratings_booking")
        # Ratings saved against a booking only: attach the booking's finished parking.
        cursor.execute("""UPDATE IGNORE ratings r SET session_id = (
                              SELECT MIN(x.id) FROM parking_sessions x
                              WHERE x.booking_id = r.booking_id AND x.exit_at IS NOT NULL)
                          WHERE r.session_id IS NULL AND r.booking_id IS NOT NULL""")
        cursor.execute("""INSERT IGNORE INTO ratings (booking_id, session_id, reviewer_id, reviewee_id,
                             direction, rating, comment, created_at, updated_at)
                          SELECT p.booking_id, r.session_id, r.reviewer_id, r.reviewee_id, r.direction,
                                 r.rating, r.comment, r.created_at, r.updated_at
                          FROM reviews r JOIN parking_sessions p ON p.id = r.session_id""")
        _add_column(cursor, "support_tickets", "booking_id", "INT NULL")
        # Conversation of a ticket (the user and the system admin).
        cursor.execute("""CREATE TABLE IF NOT EXISTS ticket_messages (
            id INT AUTO_INCREMENT PRIMARY KEY, ticket_id INT NOT NULL, sender_id INT NOT NULL,
            sender_role VARCHAR(20) NOT NULL, body VARCHAR(2000) NOT NULL, created_at DATETIME NOT NULL,
            INDEX ix_ticket_messages_ticket (ticket_id, created_at))""")
        # Older tickets: their description (and any reply) become the first messages.
        cursor.execute("""INSERT INTO ticket_messages (ticket_id, sender_id, sender_role, body, created_at)
                          SELECT t.id, t.user_id, t.user_role, t.description, t.created_at
                          FROM support_tickets t
                          WHERE NOT EXISTS (SELECT 1 FROM ticket_messages m WHERE m.ticket_id = t.id)""")
        cursor.execute("""INSERT INTO ticket_messages (ticket_id, sender_id, sender_role, body, created_at)
                          SELECT t.id, t.responded_by, 'admin', t.response, t.responded_at
                          FROM support_tickets t
                          WHERE t.response IS NOT NULL AND t.responded_by IS NOT NULL
                            AND t.responded_at IS NOT NULL
                            AND (SELECT COUNT(*) FROM ticket_messages m WHERE m.ticket_id = t.id) = 1""")
        db.commit()
    finally:
        cursor.close()
        db.close()


def _has_index(cursor, table: str, index: str) -> bool:
    cursor.execute("""SELECT COUNT(*) FROM information_schema.STATISTICS
                      WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s""",
                   (table, index))
    row = cursor.fetchone()
    return bool(row[0] if not isinstance(row, dict) else list(row.values())[0])


def _add_column(cursor, table: str, column: str, definition: str) -> None:
    cursor.execute("""SELECT COUNT(*) FROM information_schema.COLUMNS
                      WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s""",
                   (table, column))
    row = cursor.fetchone()
    count = row[0] if not isinstance(row, dict) else list(row.values())[0]
    if not count:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


# ---------------------------------------------------------------------------
# Pure helpers (unit tested in backend/tests/test_member_4.py)
# ---------------------------------------------------------------------------


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def overstay_minutes(booking_end: datetime, exit_at: datetime) -> int:
    """Whole minutes the vehicle stayed after its booking ended (0 if on time)."""
    if exit_at <= booking_end:
        return 0
    return int((exit_at - booking_end).total_seconds() // 60)


def fine_for(overstay: int, fine_per_hour, grace_minutes: int) -> tuple[int, Decimal]:
    """(billed hours, amount): every started hour past the grace period is charged."""
    chargeable = max(0, overstay - max(0, grace_minutes))
    hours = math.ceil(chargeable / 60) if chargeable else 0
    return hours, money(money(fine_per_hour) * hours)


def clean_text(value: str | None, *, required: bool = False, label: str = "Text") -> str | None:
    text = " ".join(str(value or "").split())
    if required and not text:
        raise ValueError(f"{label} is required.")
    return text or None


def rating_summary(ratings: list[int]) -> dict:
    if not ratings:
        return {"average": None, "count": 0}
    return {"average": round(sum(ratings) / len(ratings), 1), "count": len(ratings)}


def in_window(value: datetime | None, start: datetime | None, end: datetime | None) -> bool:
    if value is None:
        return False
    return (start is None or value >= start) and (end is None or value < end)


# ---------------------------------------------------------------------------
# Shared SQL helpers
# ---------------------------------------------------------------------------

# The driver of a parking session: the booking's owner, else the account the
# plate is registered to (walk-ins of registered vehicles).
SESSION_DRIVER = f"""COALESCE(
    (SELECT o.user_id FROM booking_owners o WHERE o.booking_id = p.booking_id),
    (SELECT v.user_id FROM vehicles v WHERE v.plate_key = {SESSION_PLATE_KEY} LIMIT 1))"""


def _fine_settings(cursor, host_id: int | None) -> tuple[Decimal, int]:
    if host_id is not None:
        cursor.execute("SELECT fine_per_hour, grace_minutes FROM fine_settings WHERE host_id = %s",
                       (host_id,))
        row = cursor.fetchone()
        if row:
            row = row if isinstance(row, dict) else {"fine_per_hour": row[0], "grace_minutes": row[1]}
            return money(row["fine_per_hour"]), int(row["grace_minutes"])
    return DEFAULT_FINE_PER_HOUR, DEFAULT_GRACE_MINUTES


def sync_fines(cursor) -> int:
    """Create a violation for every finished, booked session that overstayed.

    Idempotent: sessions that already have a violation are skipped
    (violations.session_id is UNIQUE). Returns how many were created.
    """
    cursor.execute(f"""
        SELECT p.id AS session_id, p.booking_id, p.slot_id, p.vehicle_plate, p.exit_at,
               b.end_at AS booking_end, s.host_id, {SESSION_DRIVER} AS user_id,
               {SESSION_PLATE_KEY} AS pkey
        FROM parking_sessions p
        JOIN bookings b ON b.id = p.booking_id
        JOIN slots s ON s.id = p.slot_id
        LEFT JOIN violations x ON x.session_id = p.id
        WHERE p.exit_at IS NOT NULL AND p.exit_at > b.end_at AND x.id IS NULL
        LIMIT 500""")
    rows = list(cursor.fetchall())
    created = 0
    now = utcnow()
    for row in rows:
        rate, grace = _fine_settings(cursor, row["host_id"])
        overstay = overstay_minutes(row["booking_end"], row["exit_at"])
        hours, amount = fine_for(overstay, rate, grace)
        if amount <= 0:
            # Inside the grace period: nothing to charge, but remember we checked.
            status = "waived"
            reason = f"Within the {grace}-minute grace period."
        else:
            status, reason = "pending", None
        cursor.execute("""INSERT IGNORE INTO violations
            (session_id, booking_id, slot_id, host_id, user_id, vehicle_plate, plate_key,
             booking_end, exit_at, overstay_minutes, grace_minutes, billed_hours, fine_per_hour,
             amount, status, waive_reason, waived_at, created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (row["session_id"], row["booking_id"], row["slot_id"], row["host_id"], row["user_id"],
             row["vehicle_plate"], row["pkey"], row["booking_end"], row["exit_at"], overstay, grace,
             hours, rate, amount, status, reason, now if status == "waived" else None, now))
        created += cursor.rowcount
    return created


def _sync_now() -> int:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        count = sync_fines(cursor)
        db.commit()
        return count
    finally:
        cursor.close()
        db.close()


async def fine_sync_loop(interval: float = FINE_SYNC_SECONDS) -> None:
    """Background task (started in main.py): turns overstays into fines."""
    while True:
        try:
            count = await asyncio.to_thread(_sync_now)
            if count:
                logger.info("Recorded %s new overstay violation(s).", count)
        except Exception:  # keep running if the database is briefly unreachable
            logger.exception("Could not sync overstay fines")
        await asyncio.sleep(interval)


VIOLATION_SELECT = """
    SELECT x.*, s.code AS slot_code, a.name AS area_name,
           u.full_name AS driver_name, w.full_name AS waived_by_name
    FROM violations x
    JOIN slots s ON s.id = x.slot_id JOIN parking_areas a ON a.id = s.area_id
    LEFT JOIN users u ON u.id = x.user_id
    LEFT JOIN users w ON w.id = x.waived_by
"""


def _violation_out(row: dict) -> dict:
    return {
        "id": row["id"], "session_id": row["session_id"], "booking_id": row["booking_id"],
        "vehicle_plate": row["vehicle_plate"], "slot_code": row["slot_code"],
        "area_name": row["area_name"], "driver_name": row.get("driver_name"),
        "booking_end": as_utc(row["booking_end"]), "exit_at": as_utc(row["exit_at"]),
        "overstay_minutes": int(row["overstay_minutes"]), "grace_minutes": int(row["grace_minutes"]),
        "billed_hours": int(row["billed_hours"]), "fine_per_hour": float(row["fine_per_hour"]),
        "amount": float(row["amount"]), "currency": CURRENCY, "status": row["status"],
        "payment_method": row["payment_method"], "transaction_ref": row["transaction_ref"],
        "paid_at": as_utc(row["paid_at"]), "waive_reason": row["waive_reason"],
        "waived_by": row.get("waived_by_name"), "waived_at": as_utc(row["waived_at"]),
        "created_at": as_utc(row["created_at"]),
    }


# ---------------------------------------------------------------------------
# Module 1 F4: vehicle parking history
# ---------------------------------------------------------------------------


def _my_vehicle(cursor, vehicle_id: int, user_id: int) -> dict:
    cursor.execute("""SELECT id, plate, plate_key, vehicle_type, approval_status
                      FROM vehicles WHERE id = %s AND user_id = %s""", (vehicle_id, user_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Vehicle not found.")
    return row


@history_router.get("/vehicles")
def history_vehicles(user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        sync_fines(cursor)
        db.commit()
        cursor.execute(f"""
            SELECT v.id, v.plate, v.plate_key, v.vehicle_type, v.approval_status,
                   (SELECT COUNT(*) FROM bookings b JOIN booking_owners o ON o.booking_id = b.id
                     WHERE o.user_id = v.user_id AND {BOOKING_PLATE_KEY} = v.plate_key) AS bookings,
                   (SELECT COUNT(*) FROM parking_sessions p WHERE {SESSION_PLATE_KEY} = v.plate_key) AS sessions,
                   (SELECT COALESCE(SUM(d.amount), 0) FROM bookings b
                     JOIN booking_owners o ON o.booking_id = b.id
                     JOIN prebooking_details d ON d.booking_id = b.id
                     WHERE o.user_id = v.user_id AND d.payment_status = 'paid'
                       AND {BOOKING_PLATE_KEY} = v.plate_key) AS parking_paid,
                   (SELECT COALESCE(SUM(x.amount), 0) FROM violations x
                     WHERE x.plate_key = v.plate_key AND x.user_id = v.user_id
                       AND x.status = 'paid') AS fines_paid,
                   (SELECT COALESCE(SUM(x.amount), 0) FROM violations x
                     WHERE x.plate_key = v.plate_key AND x.user_id = v.user_id
                       AND x.status = 'pending') AS fines_due
            FROM vehicles v WHERE v.user_id = %s ORDER BY v.created_at, v.id""", (user["id"],))
        vehicles = [{
            "id": r["id"], "plate": r["plate"], "vehicle_type": r["vehicle_type"],
            "approval_status": r["approval_status"], "bookings": int(r["bookings"]),
            "sessions": int(r["sessions"]),
            "total_spent": float(money(r["parking_paid"]) + money(r["fines_paid"])),
            "fines_due": float(money(r["fines_due"])), "currency": CURRENCY,
        } for r in cursor.fetchall()]
        return {"vehicles": vehicles}
    finally:
        cursor.close()
        db.close()


@history_router.get("/vehicles/{vehicle_id}")
def vehicle_history(vehicle_id: int, user: CurrentDriver,
                    date_from: datetime | None = Query(None),
                    date_to: datetime | None = Query(None)) -> dict:
    start = normalize_datetime(date_from) if date_from else None
    end = normalize_datetime(date_to) if date_to else None
    if start and end and end <= start:
        raise HTTPException(status_code=422, detail="The 'to' date must be after the 'from' date.")
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        sync_fines(cursor)
        db.commit()
        vehicle = _my_vehicle(cursor, vehicle_id, user["id"])
        key = vehicle["plate_key"]

        # Bookings (with their fee and pre-payment, if any) and the session they led to.
        cursor.execute(f"""
            SELECT b.id, b.start_at, b.end_at, b.status, s.code AS slot_code, s.floor,
                   s.slot_type, a.name AS area_name, d.amount, d.billed_hours, d.hourly_rate,
                   d.payment_status, d.payment_method, d.transaction_ref, d.paid_at
            FROM bookings b JOIN booking_owners o ON o.booking_id = b.id
            JOIN slots s ON s.id = b.slot_id JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN prebooking_details d ON d.booking_id = b.id
            WHERE o.user_id = %s AND {BOOKING_PLATE_KEY} = %s
            ORDER BY b.start_at DESC""", (user["id"], key))
        bookings = list(cursor.fetchall())

        cursor.execute(f"""
            SELECT p.id, p.booking_id, p.entry_at, p.exit_at, p.gate, p.status,
                   s.code AS slot_code, s.floor, a.name AS area_name
            FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
            JOIN parking_areas a ON a.id = s.area_id
            WHERE {SESSION_PLATE_KEY} = %s
              AND (p.booking_id IS NULL OR p.booking_id IN
                   (SELECT booking_id FROM booking_owners WHERE user_id = %s))
            ORDER BY p.entry_at DESC""", (key, user["id"]))
        sessions = list(cursor.fetchall())

        cursor.execute(VIOLATION_SELECT + " WHERE x.plate_key = %s AND x.user_id = %s"
                       " ORDER BY x.exit_at DESC", (key, user["id"]))
        fines = [_violation_out(r) for r in cursor.fetchall()]

        events: list[dict] = []
        for b in bookings:
            if not in_window(b["start_at"], start, end):
                continue
            minutes = int((b["end_at"] - b["start_at"]).total_seconds() // 60)
            events.append({
                "kind": "booking", "id": b["id"], "at": as_utc(b["start_at"]),
                "title": f"Booking #{b['id']} · slot {b['slot_code']}",
                "slot_code": b["slot_code"], "area_name": b["area_name"], "floor": b["floor"],
                "start_at": as_utc(b["start_at"]), "end_at": as_utc(b["end_at"]),
                "duration_minutes": minutes, "status": b["status"],
                "amount": float(b["amount"]) if b["amount"] is not None else None,
            })
            if b["payment_status"] == "paid" and b["paid_at"] is not None:
                events.append({
                    "kind": "payment", "id": f"b{b['id']}", "at": as_utc(b["paid_at"]),
                    "title": f"Pre-payment for booking #{b['id']}", "slot_code": b["slot_code"],
                    "area_name": b["area_name"], "amount": float(b["amount"]),
                    "method": b["payment_method"], "reference": b["transaction_ref"], "status": "paid",
                })
        for p in sessions:
            if not in_window(p["entry_at"], start, end):
                continue
            minutes = (int((p["exit_at"] - p["entry_at"]).total_seconds() // 60)
                       if p["exit_at"] else None)
            events.append({
                "kind": "session", "id": p["id"], "at": as_utc(p["entry_at"]),
                "title": f"Parked in slot {p['slot_code']}" + ("" if p["booking_id"] else " (walk-in)"),
                "slot_code": p["slot_code"], "area_name": p["area_name"], "floor": p["floor"],
                "gate": p["gate"], "entry_at": as_utc(p["entry_at"]), "exit_at": as_utc(p["exit_at"]),
                "duration_minutes": minutes, "booking_id": p["booking_id"],
                "status": "parked" if p["exit_at"] is None else "completed",
            })
        for f in fines:
            raw_exit = f["exit_at"].replace(tzinfo=None) if f["exit_at"] else None
            if not in_window(raw_exit, start, end):
                continue
            events.append({**f, "kind": "fine", "at": f["exit_at"],
                           "title": f"Overstay fine · {f['overstay_minutes']} min late"})
            if f["status"] == "paid" and f["paid_at"]:
                events.append({
                    "kind": "payment", "id": f"f{f['id']}", "at": f["paid_at"],
                    "title": f"Fine payment #{f['id']}", "slot_code": f["slot_code"],
                    "area_name": f["area_name"], "amount": f["amount"],
                    "method": f["payment_method"], "reference": f["transaction_ref"], "status": "paid",
                })
        events.sort(key=lambda e: e["at"], reverse=True)

        payments = [e for e in events if e["kind"] == "payment"]
        window_fines = [e for e in events if e["kind"] == "fine"]
        parked_minutes = sum(e["duration_minutes"] or 0 for e in events if e["kind"] == "session")
        summary = {
            "bookings": sum(1 for e in events if e["kind"] == "booking"),
            "sessions": sum(1 for e in events if e["kind"] == "session"),
            "parked_minutes": parked_minutes,
            "total_paid": float(sum(money(e["amount"]) for e in payments)),
            "fines_total": float(sum(money(e["amount"]) for e in window_fines
                                     if e["status"] != "waived")),
            "fines_due": float(sum(money(e["amount"]) for e in window_fines
                                   if e["status"] == "pending")),
            "currency": CURRENCY,
        }
        return {"vehicle": {"id": vehicle["id"], "plate": vehicle["plate"],
                            "vehicle_type": vehicle["vehicle_type"],
                            "approval_status": vehicle["approval_status"]},
                "summary": summary, "events": events}
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Module 3 F4: fines (driver side)
# ---------------------------------------------------------------------------


class FinePayRequest(BaseModel):
    method: Literal["Card", "Online"]


def process_fine_payment(*, violation_id: int, amount: Decimal, method: str) -> str:
    """Simulated gateway (development); returns the transaction reference.
    Replace with the SSLCommerz sandbox call in Module 4."""
    return f"SIM-F{violation_id}-{secrets.token_hex(4).upper()}"


@fines_router.get("")
def my_fines(user: CurrentDriver,
             status: Literal["pending", "paid", "waived"] | None = Query(None)) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        sync_fines(cursor)
        db.commit()
        sql = VIOLATION_SELECT + " WHERE x.user_id = %s"
        params: list = [user["id"]]
        if status:
            sql += " AND x.status = %s"
            params.append(status)
        cursor.execute(sql + " ORDER BY x.exit_at DESC", tuple(params))
        fines = [_violation_out(r) for r in cursor.fetchall()]
        cursor.execute("""SELECT status, COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total
                          FROM violations WHERE user_id = %s GROUP BY status""", (user["id"],))
        stats = {r["status"]: {"count": int(r["n"]), "total": float(r["total"])}
                 for r in cursor.fetchall()}
        return {"fines": fines, "stats": stats, "currency": CURRENCY}
    finally:
        cursor.close()
        db.close()


@fines_router.post("/{violation_id}/pay")
def pay_fine(violation_id: int, payload: FinePayRequest, user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id, status, amount FROM violations WHERE id = %s AND user_id = %s FOR UPDATE",
                       (violation_id, user["id"]))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Fine not found.")
        if row["status"] != "pending":
            raise HTTPException(status_code=409, detail=f"This fine is already {row['status']}.")
        reference = process_fine_payment(violation_id=violation_id, amount=money(row["amount"]),
                                         method=payload.method)
        cursor.execute("""UPDATE violations SET status = 'paid', payment_method = %s,
                          transaction_ref = %s, paid_at = %s WHERE id = %s AND status = 'pending'""",
                       (payload.method, reference, utcnow(), violation_id))
        db.commit()
        cursor.execute(VIOLATION_SELECT + " WHERE x.id = %s", (violation_id,))
        return {"fine": _violation_out(cursor.fetchone())}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Module 3 F4: fines (host side)
# ---------------------------------------------------------------------------


class FineSettingsIn(BaseModel):
    fine_per_hour: Decimal = Field(gt=0, le=100000, decimal_places=2)
    grace_minutes: int = Field(ge=0, le=120)


class WaiveRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=300)

    @field_validator("reason")
    @classmethod
    def _reason(cls, value: str) -> str:
        text = clean_text(value, required=True, label="A reason")
        if len(text) < 3:
            raise ValueError("Write a short reason for waiving the fine.")
        return text


@host_fines_router.get("")
def host_fines(host: CurrentHost,
               status: Literal["pending", "paid", "waived"] | None = Query(None)) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        sync_fines(cursor)
        db.commit()
        rate, grace = _fine_settings(cursor, host["id"])
        sql = VIOLATION_SELECT + " WHERE x.host_id = %s"
        params: list = [host["id"]]
        if status:
            sql += " AND x.status = %s"
            params.append(status)
        cursor.execute(sql + " ORDER BY x.exit_at DESC LIMIT 300", tuple(params))
        fines = [_violation_out(r) for r in cursor.fetchall()]
        cursor.execute("""SELECT status, COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total
                          FROM violations WHERE host_id = %s GROUP BY status""", (host["id"],))
        stats = {r["status"]: {"count": int(r["n"]), "total": float(r["total"])}
                 for r in cursor.fetchall()}
        return {"settings": {"fine_per_hour": float(rate), "grace_minutes": grace,
                             "currency": CURRENCY},
                "fines": fines, "stats": stats}
    finally:
        cursor.close()
        db.close()


@host_fines_router.put("/settings")
def set_fine_settings(payload: FineSettingsIn, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""INSERT INTO fine_settings (host_id, fine_per_hour, grace_minutes, updated_at)
                          VALUES (%s, %s, %s, %s)
                          ON DUPLICATE KEY UPDATE fine_per_hour = VALUES(fine_per_hour),
                            grace_minutes = VALUES(grace_minutes), updated_at = VALUES(updated_at)""",
                       (host["id"], payload.fine_per_hour, payload.grace_minutes, utcnow()))
        db.commit()
        return {"settings": {"fine_per_hour": float(payload.fine_per_hour),
                             "grace_minutes": payload.grace_minutes, "currency": CURRENCY}}
    finally:
        cursor.close()
        db.close()


@host_fines_router.post("/{violation_id}/waive")
def waive_fine(violation_id: int, payload: WaiveRequest, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id, status FROM violations WHERE id = %s AND host_id = %s FOR UPDATE",
                       (violation_id, host["id"]))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Fine not found on your slots.")
        if row["status"] != "pending":
            raise HTTPException(status_code=409, detail=f"Only pending fines can be waived (this one is {row['status']}).")
        cursor.execute("""UPDATE violations SET status = 'waived', waive_reason = %s, waived_by = %s,
                          waived_at = %s WHERE id = %s AND status = 'pending'""",
                       (payload.reason, host["id"], utcnow(), violation_id))
        db.commit()
        cursor.execute(VIOLATION_SELECT + " WHERE x.id = %s", (violation_id,))
        return {"fine": _violation_out(cursor.fetchone())}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Shared: "a parking" = one stay of a vehicle in a slot (parking_sessions row).
# It is finished when the attendant (after the plate reader) records the exit.
# ---------------------------------------------------------------------------

PARKINGS = f"""
    SELECT p.id AS session_id, p.booking_id, p.vehicle_plate, p.entry_at, p.exit_at,
           s.code AS slot_code, s.floor, a.name AS area_name, s.host_id, hu.full_name AS host_name,
           {SESSION_DRIVER} AS driver_id
    FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
    JOIN parking_areas a ON a.id = s.area_id
    LEFT JOIN users hu ON hu.id = s.host_id
"""
# Kept for older imports: same columns under the old names.
SESSION_PARTIES = f"""
    SELECT p.id, p.booking_id, p.vehicle_plate, p.entry_at, p.exit_at, s.code AS slot_code,
           a.name AS area_name, s.host_id, {SESSION_DRIVER} AS driver_id
    FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
    JOIN parking_areas a ON a.id = s.area_id
"""


def _side(row: dict, user: dict) -> str | None:
    """'driver_to_host' / 'host_to_driver' if this user took part in the parking."""
    if user["role"] == "driver" and row.get("driver_id") == user["id"]:
        return "driver_to_host"
    if user["role"] == "host" and row.get("host_id") == user["id"]:
        return "host_to_driver"
    return None


_session_side = _side  # older name


def _my_parkings(cursor, user: dict, *, finished_only: bool, limit: int = 60) -> list[dict]:
    """Parkings this driver made, or that happened on this host's slots (newest first)."""
    done = " AND x.exit_at IS NOT NULL" if finished_only else ""
    if user["role"] == "driver":
        cursor.execute(f"SELECT * FROM ({PARKINGS}) x WHERE x.driver_id = %s{done}"
                       " ORDER BY COALESCE(x.exit_at, x.entry_at) DESC LIMIT %s", (user["id"], limit))
    else:
        cursor.execute(f"SELECT * FROM ({PARKINGS}) x WHERE x.host_id = %s{done}"
                       " ORDER BY COALESCE(x.exit_at, x.entry_at) DESC LIMIT %s", (user["id"], limit))
    return list(cursor.fetchall())


def _parking(cursor, session_id: int) -> dict | None:
    cursor.execute(f"SELECT * FROM ({PARKINGS}) x WHERE x.session_id = %s", (session_id,))
    return cursor.fetchone()


def _minutes_between(start, end) -> int | None:
    if not start or not end:
        return None
    return max(0, int((end - start).total_seconds() // 60))


def _parking_out(row: dict) -> dict:
    return {"session_id": row["session_id"], "booking_id": row["booking_id"],
            "label": f"Parking #{row['session_id']}" + (f" · Booking #{row['booking_id']}" if row["booking_id"] else " · Walk-in"),
            "vehicle_plate": row["vehicle_plate"], "slot_code": row["slot_code"],
            "floor": row.get("floor"), "area_name": row["area_name"], "host_name": row.get("host_name"),
            "entry_at": as_utc(row["entry_at"]), "exit_at": as_utc(row["exit_at"]),
            "duration_minutes": _minutes_between(row["entry_at"], row["exit_at"]),
            "status": "completed" if row["exit_at"] else "parked"}


# ---------------------------------------------------------------------------
# Module 2 F4: ratings & reviews
# ---------------------------------------------------------------------------
#
# A parking can be rated only after it is finished: the attendant (with the
# plate reader) recorded the vehicle's exit. While the vehicle is inside the
# parking is still running (and any overstay turns into a fine at exit).
# The driver rates the host and the host rates the driver, once each per
# parking; a review can be edited later, there are no replies.


class ReviewIn(BaseModel):
    session_id: int = Field(gt=0)
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment", mode="before")
    @classmethod
    def _comment(cls, value):
        return clean_text(value)


class ReviewUpdate(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment", mode="before")
    @classmethod
    def _comment(cls, value):
        return clean_text(value)


def _averages(cursor, user_ids: list[int]) -> dict[int, dict]:
    ids = sorted({int(i) for i in user_ids if i})
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    cursor.execute(f"""SELECT reviewee_id, ROUND(AVG(rating), 1) AS avg, COUNT(*) AS n
                       FROM ratings WHERE reviewee_id IN ({marks}) GROUP BY reviewee_id""", tuple(ids))
    out = {i: {"average": None, "count": 0} for i in ids}
    for r in cursor.fetchall():
        out[int(r["reviewee_id"])] = {"average": float(r["avg"]), "count": int(r["n"])}
    return out


REVIEW_SELECT = """
    SELECT r.id, r.booking_id, r.session_id, r.reviewer_id, r.reviewee_id, r.direction, r.rating,
           r.comment, r.created_at, r.updated_at,
           ur.full_name AS reviewer_name, ue.full_name AS reviewee_name,
           COALESCE(p.vehicle_plate, b.vehicle_plate) AS vehicle_plate,
           p.entry_at, COALESCE(p.exit_at, b.end_at) AS exit_at,
           s.code AS slot_code, a.name AS area_name
    FROM ratings r
    JOIN users ur ON ur.id = r.reviewer_id JOIN users ue ON ue.id = r.reviewee_id
    LEFT JOIN parking_sessions p ON p.id = r.session_id
    LEFT JOIN bookings b ON b.id = r.booking_id
    LEFT JOIN slots s ON s.id = COALESCE(p.slot_id, b.slot_id)
    LEFT JOIN parking_areas a ON a.id = s.area_id
"""


def _review_out(r: dict) -> dict:
    label = f"Parking #{r['session_id']}" if r["session_id"] else f"Booking #{r['booking_id']}"
    return {"id": r["id"], "session_id": r["session_id"], "booking_id": r["booking_id"], "label": label,
            "direction": r["direction"], "rating": int(r["rating"]), "comment": r["comment"],
            "reviewer_name": r["reviewer_name"], "reviewee_name": r["reviewee_name"],
            "reviewee_id": r["reviewee_id"], "vehicle_plate": r["vehicle_plate"],
            "slot_code": r["slot_code"], "area_name": r["area_name"],
            "entry_at": as_utc(r["entry_at"]), "exit_at": as_utc(r["exit_at"]),
            "created_at": as_utc(r["created_at"]), "updated_at": as_utc(r["updated_at"]),
            "edited": r["updated_at"] != r["created_at"]}


@reviews_router.get("/mine")
def my_reviews(user: CurrentDriverOrHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT session_id FROM ratings WHERE reviewer_id = %s AND session_id IS NOT NULL",
                       (user["id"],))
        rated = {r["session_id"] for r in cursor.fetchall()}
        to_rate = []
        for row in _my_parkings(cursor, user, finished_only=True):
            if row["session_id"] in rated:
                continue
            other = row["host_id"] if user["role"] == "driver" else row["driver_id"]
            if not other:  # walk-in of an unregistered vehicle, or a slot without a host
                continue
            to_rate.append({**_parking_out(row), "other_id": other})
        cursor.execute(f"""SELECT COUNT(*) AS n FROM ({PARKINGS}) x
                           WHERE x.exit_at IS NULL AND x.{'driver_id' if user['role'] == 'driver' else 'host_id'} = %s""",
                       (user["id"],))
        running = int(cursor.fetchone()["n"])

        cursor.execute(REVIEW_SELECT + " WHERE r.reviewer_id = %s ORDER BY r.updated_at DESC", (user["id"],))
        given = [_review_out(r) for r in cursor.fetchall()]
        cursor.execute(REVIEW_SELECT + " WHERE r.reviewee_id = %s ORDER BY r.updated_at DESC", (user["id"],))
        received = [_review_out(r) for r in cursor.fetchall()]

        others = [t["other_id"] for t in to_rate] + [g["reviewee_id"] for g in given]
        averages = _averages(cursor, others + [user["id"]])
        names = {}
        if others:
            ids = sorted(set(others))
            cursor.execute(f"SELECT id, full_name FROM users WHERE id IN ({','.join(['%s'] * len(ids))})",
                           tuple(ids))
            names = {r["id"]: r["full_name"] for r in cursor.fetchall()}
        for t in to_rate:
            t["other_name"] = names.get(t["other_id"], "")
            t["other_rating"] = averages.get(t["other_id"])
        for g in given:
            g["reviewee_rating"] = averages.get(g["reviewee_id"])
        return {"role": user["role"], "me": averages.get(user["id"], {"average": None, "count": 0}),
                "to_rate": to_rate, "running": running, "given": given, "received": received}
    finally:
        cursor.close()
        db.close()


@reviews_router.post("", status_code=201)
def create_review(payload: ReviewIn, user: CurrentDriverOrHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        row = _parking(cursor, payload.session_id)
        side = _side(row, user) if row else None
        if row is None or side is None:
            raise HTTPException(status_code=404, detail="Parking not found among yours.")
        if row["exit_at"] is None:
            raise HTTPException(status_code=409, detail=(
                "This parking is still running. You can rate it after the vehicle has left."))
        reviewee = row["host_id"] if side == "driver_to_host" else row["driver_id"]
        if not reviewee:
            raise HTTPException(status_code=409, detail="There is no account to rate for this parking.")
        cursor.execute("SELECT id FROM ratings WHERE session_id = %s AND reviewer_id = %s",
                       (payload.session_id, user["id"]))
        if cursor.fetchone():
            raise HTTPException(status_code=409, detail="You already rated this parking. Edit your review instead.")
        now = utcnow()
        cursor.execute("""INSERT INTO ratings (booking_id, session_id, reviewer_id, reviewee_id, direction,
                                               rating, comment, created_at, updated_at)
                          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                       (row["booking_id"], row["session_id"], user["id"], reviewee, side,
                        payload.rating, payload.comment, now, now))
        review_id = cursor.lastrowid
        db.commit()
        cursor.execute(REVIEW_SELECT + " WHERE r.id = %s", (review_id,))
        return {"review": _review_out(cursor.fetchone())}
    except Exception as exc:
        db.rollback()
        if getattr(exc, "errno", None) == 1062:
            raise HTTPException(status_code=409, detail="You already rated this parking.") from exc
        raise
    finally:
        cursor.close()
        db.close()


@reviews_router.put("/{review_id}")
def update_review(review_id: int, payload: ReviewUpdate, user: CurrentDriverOrHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id FROM ratings WHERE id = %s AND reviewer_id = %s", (review_id, user["id"]))
        if cursor.fetchone() is None:
            raise HTTPException(status_code=404, detail="Review not found among yours.")
        cursor.execute("UPDATE ratings SET rating = %s, comment = %s, updated_at = %s WHERE id = %s",
                       (payload.rating, payload.comment, utcnow(), review_id))
        db.commit()
        cursor.execute(REVIEW_SELECT + " WHERE r.id = %s", (review_id,))
        return {"review": _review_out(cursor.fetchone())}
    finally:
        cursor.close()
        db.close()


@reviews_router.get("/slots")
def slot_ratings(user: CurrentSupportUser) -> dict:
    """Average rating of each slot's host, keyed by slot id (for the booking screens)."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT s.id AS slot_id, s.host_id, ROUND(AVG(r.rating), 1) AS avg,
                                 COUNT(r.id) AS n
                          FROM slots s LEFT JOIN ratings r
                            ON r.reviewee_id = s.host_id AND r.direction = 'driver_to_host'
                          WHERE s.host_id IS NOT NULL GROUP BY s.id, s.host_id""")
        return {"slots": {str(r["slot_id"]): {"host_id": r["host_id"],
                                              "average": float(r["avg"]) if r["avg"] is not None else None,
                                              "count": int(r["n"])}
                          for r in cursor.fetchall()}}
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Module 2 F4: support tickets
# ---------------------------------------------------------------------------
#
# A driver or a host opens a ticket about one particular completed parking
# (the vehicle has left and its exit is recorded). Every ticket goes to
# the system admin, who sees which parking it is about, replies in the
# ticket's conversation and moves it Open -> In Review -> Resolved / Rejected.
# The person who opened it can add messages until it is resolved or rejected.

CurrentAdmin = Annotated[dict, Depends(require_roles("admin"))]
CLOSED = ("resolved", "rejected")


class TicketIn(BaseModel):
    category: Literal["Wrong plate recognition", "Incorrect charge", "Fine dispute",
                      "Misuse of a slot", "Other"]
    subject: str = Field(min_length=3, max_length=150)
    description: str = Field(min_length=10, max_length=2000)
    session_id: int | None = Field(default=None, gt=0)
    booking_id: int | None = Field(default=None, gt=0)

    @field_validator("subject")
    @classmethod
    def _subject(cls, value: str) -> str:
        text = clean_text(value, required=True, label="Subject")
        if len(text) < 3:
            raise ValueError("Subject is too short.")
        return text

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        text = str(value).strip()
        if len(text) < 10:
            raise ValueError("Describe the problem in at least 10 characters.")
        return text


class TicketMessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)

    @field_validator("body")
    @classmethod
    def _body(cls, value: str) -> str:
        text = str(value).strip()
        if not text:
            raise ValueError("Write a message.")
        return text


class TicketUpdate(BaseModel):
    status: Literal["open", "in_review", "resolved", "rejected"]
    response: str | None = Field(default=None, max_length=2000)

    @field_validator("response", mode="before")
    @classmethod
    def _response(cls, value):
        text = str(value or "").strip()
        return text or None


TICKET_SELECT = """
    SELECT t.*, u.full_name AS user_name, u.email AS user_email, u.phone AS user_phone,
           COALESCE(p.vehicle_plate, b.vehicle_plate) AS vehicle_plate,
           p.entry_at, p.exit_at, b.start_at AS booking_start, b.end_at AS booking_end,
           b.status AS booking_status, COALESCE(p.booking_id, t.booking_id) AS any_booking_id,
           s.code AS slot_code, s.floor, a.name AS area_name, hu.full_name AS host_name,
           (SELECT COUNT(*) FROM ticket_messages m WHERE m.ticket_id = t.id) AS message_count,
           (SELECT MAX(m.created_at) FROM ticket_messages m WHERE m.ticket_id = t.id) AS last_message_at
    FROM support_tickets t JOIN users u ON u.id = t.user_id
    LEFT JOIN parking_sessions p ON p.id = t.session_id
    LEFT JOIN bookings b ON b.id = COALESCE(t.booking_id, p.booking_id)
    LEFT JOIN slots s ON s.id = COALESCE(p.slot_id, b.slot_id)
    LEFT JOIN parking_areas a ON a.id = s.area_id
    LEFT JOIN users hu ON hu.id = s.host_id
"""


def _ticket_out(t: dict) -> dict:
    if t["session_id"]:
        about = f"Parking #{t['session_id']}"
    elif t.get("booking_id"):
        about = f"Booking #{t['booking_id']}"
    else:
        about = None
    return {"id": t["id"], "user_name": t["user_name"], "user_role": t["user_role"],
            "user_email": t.get("user_email"), "user_phone": t.get("user_phone"),
            "category": t["category"], "subject": t["subject"], "description": t["description"],
            "status": t["status"], "about": about,
            "parking": {"session_id": t["session_id"], "booking_id": t.get("any_booking_id"),
                        "vehicle_plate": t["vehicle_plate"], "slot_code": t["slot_code"],
                        "floor": t.get("floor"), "area_name": t["area_name"], "host_name": t.get("host_name"),
                        "entry_at": as_utc(t.get("entry_at")), "exit_at": as_utc(t.get("exit_at")),
                        "booking_start": as_utc(t.get("booking_start")), "booking_end": as_utc(t.get("booking_end")),
                        "booking_status": t.get("booking_status")} if about else None,
            "message_count": int(t.get("message_count") or 0),
            "last_message_at": as_utc(t.get("last_message_at")),
            "created_at": as_utc(t["created_at"]), "updated_at": as_utc(t["updated_at"])}


def _messages(cursor, ticket_id: int) -> list[dict]:
    cursor.execute("""SELECT m.id, m.sender_role, m.body, m.created_at, u.full_name AS sender_name
                      FROM ticket_messages m LEFT JOIN users u ON u.id = m.sender_id
                      WHERE m.ticket_id = %s ORDER BY m.created_at, m.id""", (ticket_id,))
    return [{"id": m["id"], "sender_role": m["sender_role"],
             "sender_name": "ParkingLagbe Support" if m["sender_role"] == "admin" else m["sender_name"],
             "body": m["body"], "created_at": as_utc(m["created_at"])} for m in cursor.fetchall()]


def _ticket_for(cursor, ticket_id: int, user: dict) -> dict:
    """A ticket the user may see: their own, or any for the admin."""
    if user["role"] == "admin":
        cursor.execute(TICKET_SELECT + " WHERE t.id = %s", (ticket_id,))
    else:
        cursor.execute(TICKET_SELECT + " WHERE t.id = %s AND t.user_id = %s", (ticket_id, user["id"]))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    return row


def _add_message(cursor, ticket_id: int, user: dict, body: str) -> None:
    now = utcnow()
    cursor.execute("""INSERT INTO ticket_messages (ticket_id, sender_id, sender_role, body, created_at)
                      VALUES (%s, %s, %s, %s, %s)""", (ticket_id, user["id"], user["role"], body, now))
    if user["role"] == "admin":
        cursor.execute("""UPDATE support_tickets SET response = %s, responded_by = %s, responded_at = %s,
                          updated_at = %s WHERE id = %s""", (body, user["id"], now, now, ticket_id))
    else:
        cursor.execute("UPDATE support_tickets SET updated_at = %s WHERE id = %s", (now, ticket_id))


@support_router.get("/sessions")
def ticket_parkings(user: CurrentDriverOrHost) -> dict:
    """The completed parkings (vehicle has left) a ticket can be about."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        parkings = [_parking_out(r) for r in _my_parkings(cursor, user, finished_only=True, limit=40)]
        return {"parkings": parkings, "bookings": [], "categories": list(TICKET_CATEGORIES)}
    finally:
        cursor.close()
        db.close()


@support_router.get("/mine")
def my_tickets(user: CurrentDriverOrHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(TICKET_SELECT + " WHERE t.user_id = %s ORDER BY t.updated_at DESC", (user["id"],))
        return {"tickets": [_ticket_out(t) for t in cursor.fetchall()], "categories": list(TICKET_CATEGORIES)}
    finally:
        cursor.close()
        db.close()


@support_router.post("", status_code=201)
def create_ticket(payload: TicketIn, user: CurrentDriverOrHost) -> dict:
    if not payload.session_id:
        raise HTTPException(status_code=422, detail="Choose the completed parking this ticket is about.")
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        row = _parking(cursor, payload.session_id)
        if row is None or _side(row, user) is None:
            raise HTTPException(status_code=404, detail="Parking not found among yours.")
        if row["exit_at"] is None:
            raise HTTPException(status_code=409, detail=(
                "This parking is still running. You can open a ticket after the vehicle has left."))
        session_id, booking_id, host_id = row["session_id"], row["booking_id"], row["host_id"]
        now = utcnow()
        cursor.execute("""INSERT INTO support_tickets (user_id, user_role, category, subject, description,
                                                       session_id, booking_id, host_id, status,
                                                       created_at, updated_at)
                          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'open', %s, %s)""",
                       (user["id"], user["role"], payload.category, payload.subject, payload.description,
                        session_id, booking_id, host_id, now, now))
        ticket_id = cursor.lastrowid
        cursor.execute("""INSERT INTO ticket_messages (ticket_id, sender_id, sender_role, body, created_at)
                          VALUES (%s, %s, %s, %s, %s)""",
                       (ticket_id, user["id"], user["role"], payload.description, now))
        db.commit()
        cursor.execute(TICKET_SELECT + " WHERE t.id = %s", (ticket_id,))
        return {"ticket": _ticket_out(cursor.fetchone())}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@support_router.get("/inbox")
def ticket_inbox(admin: CurrentAdmin,
                 status: Literal["open", "in_review", "resolved", "rejected"] | None = Query(None),
                 q: str | None = Query(None, max_length=100)) -> dict:
    """System admin: every ticket from drivers and hosts."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT status, COUNT(*) AS n FROM support_tickets GROUP BY status")
        counts = {s: 0 for s in TICKET_STATUSES}
        for r in cursor.fetchall():
            counts[r["status"]] = int(r["n"])
        sql, params = TICKET_SELECT + " WHERE 1 = 1", []
        if status:
            sql += " AND t.status = %s"
            params.append(status)
        text = clean_text(q)
        if text:
            like = f"%{text}%"
            sql += (" AND (t.subject LIKE %s OR u.full_name LIKE %s OR p.vehicle_plate LIKE %s"
                    " OR b.vehicle_plate LIKE %s OR s.code LIKE %s OR CAST(t.id AS CHAR) = %s)")
            params += [like, like, like, like, like, text.lstrip("#")]
        cursor.execute(sql + " ORDER BY FIELD(t.status, 'open', 'in_review', 'resolved', 'rejected'),"
                             " t.updated_at DESC LIMIT 300", tuple(params))
        return {"tickets": [_ticket_out(t) for t in cursor.fetchall()], "counts": counts}
    finally:
        cursor.close()
        db.close()


@support_router.get("/{ticket_id}")
def ticket_detail(ticket_id: int, user: CurrentSupportUser) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        ticket = _ticket_out(_ticket_for(cursor, ticket_id, user))
        return {"ticket": ticket, "messages": _messages(cursor, ticket_id)}
    finally:
        cursor.close()
        db.close()


@support_router.post("/{ticket_id}/messages", status_code=201)
def add_ticket_message(ticket_id: int, payload: TicketMessageIn, user: CurrentSupportUser) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        row = _ticket_for(cursor, ticket_id, user)
        if user["role"] != "admin" and row["status"] in CLOSED:
            raise HTTPException(status_code=409, detail=(
                f"This ticket is {row['status']}. Open a new ticket if you still need help."))
        _add_message(cursor, ticket_id, user, payload.body)
        db.commit()
        return {"ticket": _ticket_out(_ticket_for(cursor, ticket_id, user)),
                "messages": _messages(cursor, ticket_id)}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@support_router.patch("/{ticket_id}")
def update_ticket(ticket_id: int, payload: TicketUpdate, admin: CurrentAdmin) -> dict:
    """System admin: change the status, optionally with a message to the user."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        row = _ticket_for(cursor, ticket_id, admin)
        if payload.status in CLOSED and not payload.response:
            raise HTTPException(status_code=422, detail="Write a reply before resolving or rejecting a ticket.")
        if payload.response:
            _add_message(cursor, ticket_id, admin, payload.response)
        cursor.execute("UPDATE support_tickets SET status = %s, updated_at = %s WHERE id = %s",
                       (payload.status, utcnow(), ticket_id))
        db.commit()
        _ = row
        return {"ticket": _ticket_out(_ticket_for(cursor, ticket_id, admin)),
                "messages": _messages(cursor, ticket_id)}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()

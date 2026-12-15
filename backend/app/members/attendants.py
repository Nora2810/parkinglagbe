"""Common workflow: attendants (guards) who record vehicle entry and exit.

Host (manages their own attendants)
    GET    /api/v1/host/attendants          my attendants + recent entries/exits on my slots
    POST   /api/v1/host/attendants          create an attendant account (name, phone, password...)
    PUT    /api/v1/host/attendants/{id}     change details, turn the account on/off, set a new password
    DELETE /api/v1/host/attendants/{id}     remove the account

Attendant
    POST   /api/v1/auth/attendant-login     sign in with phone number + the password the host set
    GET    /api/v1/attendant/overview       the slots of my gate's area, who is parked, expected arrivals
    POST   /api/v1/attendant/entry          a vehicle entered a slot (logged at my gate)
    POST   /api/v1/attendant/exit/{id}      a parked vehicle left (logged at my gate)
    GET    /api/v1/attendant/gate-history   the vehicles logged at my gate, with fee and overstay
                                            (?start=&end= Dhaka days); the host's view is in gates.py

Rules
    * A host can create as many attendants as they need. Each attendant works
      only on the slots of the host who created them.
    * Only the host changes an attendant's profile; attendants cannot edit their
      own details, photo or password, and cannot change slots, rates or bookings.
    * An attendant signs in with their phone number (unique among attendants)
      and the password the host set. Turning an account off or setting a new
      password signs the attendant out everywhere.
    * Gates (Module 3 F1): the host adds gates to a parking area and gives each
      attendant one gate. Every entry and exit is logged at the attendant's
      gate, in that gate's area, and only if the gate allows it (an entry-only
      gate cannot log exits and the other way round). An attendant without a
      gate cannot log vehicles.
    * Entry: the slot must be active and empty, and the vehicle must not be
      parked anywhere else. If the slot is booked now (or within 15 minutes),
      only the booked vehicle may enter, and only if its booking is paid.
      Otherwise the vehicle is a walk-in.
"""

from __future__ import annotations

import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import (
    _new_session, clean_nid_no, public_user, require_roles,
)
from backend.app.members.gate_rules import dhaka_range, gate_label, kind_allows
from backend.app.members.gates import check_gate_owned, gate_history, list_host_gates
from backend.app.members.member_1 import BOOKING_PLATE_KEY, as_utc, clean_plate, plate_key
from backend.app.members.member_2 import CurrentHost
from backend.app.security import hash_password, verify_password

host_router = APIRouter(prefix="/api/v1/host/attendants", tags=["attendants"])
login_router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])
attendant_router = APIRouter(prefix="/api/v1/attendant", tags=["attendants"])

SHIFTS = ("Morning", "Evening", "Night", "Full day")
ENTRY_GRACE = timedelta(minutes=15)  # a booked driver may arrive this early
BAD_LOGIN = "Phone number or password is incorrect."
PLATE_RECOGNIZER_URL = "https://api.platerecognizer.com/v1/plate-reader/"
MAX_PLATE_IMAGE_BYTES = 3 * 1024 * 1024


# ---------------------------------------------------------------------------
# Schema (idempotent, called on startup)
# ---------------------------------------------------------------------------


def ensure_attendant_schema() -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""CREATE TABLE IF NOT EXISTS attendants (
            user_id INT PRIMARY KEY, host_id INT NOT NULL,
            phone_key VARCHAR(15) NOT NULL UNIQUE,
            nid_no VARCHAR(17) NULL, address VARCHAR(200) NULL, shift VARCHAR(20) NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
            INDEX ix_attendants_host (host_id),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (host_id) REFERENCES users(id) ON DELETE CASCADE)""")
        # Who recorded each entry / exit (shown to the host).
        cursor.execute("""SELECT column_name FROM information_schema.columns
                          WHERE table_schema = DATABASE() AND table_name = 'parking_sessions'""")
        existing = {str(row[0]).lower() for row in cursor.fetchall()}
        if "entry_by" not in existing:
            cursor.execute("ALTER TABLE parking_sessions ADD COLUMN entry_by INT NULL")
        if "exit_by" not in existing:
            cursor.execute("ALTER TABLE parking_sessions ADD COLUMN exit_by INT NULL")
        if "expected_exit_at" not in existing:
            cursor.execute("ALTER TABLE parking_sessions ADD COLUMN expected_exit_at DATETIME NULL")
        # The gate each attendant works at (gates.py creates the gates table first).
        cursor.execute("""SELECT column_name FROM information_schema.columns
                          WHERE table_schema = DATABASE() AND table_name = 'attendants'""")
        have = {str(row[0]).lower() for row in cursor.fetchall()}
        if "gate_id" not in have:
            cursor.execute("ALTER TABLE attendants ADD COLUMN gate_id INT NULL")
            cursor.execute("CREATE INDEX ix_attendants_gate ON attendants (gate_id)")
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Pure helpers (unit tested in backend/tests/test_attendants.py)
# ---------------------------------------------------------------------------

BD_MOBILE_RE = re.compile(r"01[3-9]\d{8}")


def clean_bd_mobile(value: str) -> str:
    """Bangladeshi mobile number as 01XXXXXXXXX; accepts +880 / 880, spaces and dashes."""
    raw = str(value).strip()
    if not re.fullmatch(r"\+?[\d\s\-()]+", raw):
        raise ValueError("Enter a Bangladeshi mobile number, e.g. 01712345678.")
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("880") and len(digits) == 13:
        digits = "0" + digits[3:]
    if not BD_MOBILE_RE.fullmatch(digits):
        raise ValueError("Enter a Bangladeshi mobile number, e.g. 01712345678.")
    return digits


def check_password(value: str) -> str:
    if len(value) < 10:
        raise ValueError("Password must be at least 10 characters.")
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password is too long (max 72 bytes).")
    return value


def clean_name(value: str) -> str:
    name = " ".join(str(value).split())
    if len(name) < 2:
        raise ValueError("Enter the attendant's full name.")
    return name


def optional_text(value: str | None) -> str | None:
    text = " ".join(str(value).split()) if value is not None else ""
    return text or None


def stay_minutes(entry_at: datetime, exit_at: datetime) -> int:
    return max(0, int((exit_at - entry_at).total_seconds() // 60))


def overstay_minutes(exit_at: datetime, booking_end: datetime | None) -> int:
    """Minutes the vehicle stayed past its booking (0 for walk-ins and on-time exits)."""
    if booking_end is None or exit_at <= booking_end:
        return 0
    return int((exit_at - booking_end).total_seconds() // 60)


# ---------------------------------------------------------------------------
# Host: manage attendants
# ---------------------------------------------------------------------------


class AttendantDetails(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=7, max_length=30)
    nid_no: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=200)
    shift: Literal["Morning", "Evening", "Night", "Full day"] | None = None
    gate_id: int | None = Field(default=None, gt=0)  # one of the host's gates

    @field_validator("full_name")
    @classmethod
    def _name(cls, value: str) -> str:
        return clean_name(value)

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        return clean_bd_mobile(value)

    @field_validator("nid_no")
    @classmethod
    def _nid(cls, value: str | None) -> str | None:
        return clean_nid_no(value) if value and value.strip() else None

    @field_validator("address", mode="before")
    @classmethod
    def _address(cls, value: str | None) -> str | None:
        return optional_text(value)


class AttendantCreate(AttendantDetails):
    password: str = Field(min_length=1, max_length=200)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return check_password(value)


class AttendantUpdate(AttendantDetails):
    is_active: bool = True
    new_password: str | None = Field(default=None, max_length=200)  # empty = keep

    @field_validator("new_password")
    @classmethod
    def _password(cls, value: str | None) -> str | None:
        return check_password(value) if value else None


ATTENDANT_SELECT = """
    SELECT u.id, u.full_name, u.phone, u.is_active, a.nid_no, a.address, a.shift, a.created_at,
           a.gate_id, g.name AS gate_name, g.kind AS gate_kind, ga.name AS gate_area,
           (SELECT COUNT(*) FROM parking_sessions p WHERE p.entry_by = u.id AND p.entry_at >= %s) AS entries_today,
           (SELECT COUNT(*) FROM parking_sessions p WHERE p.exit_by = u.id AND p.exit_at >= %s) AS exits_today,
           (SELECT MAX(GREATEST(p.entry_at, COALESCE(p.exit_at, p.entry_at))) FROM parking_sessions p
             WHERE p.entry_by = u.id OR p.exit_by = u.id) AS last_activity
    FROM attendants a JOIN users u ON u.id = a.user_id
    LEFT JOIN gates g ON g.id = a.gate_id
    LEFT JOIN parking_areas ga ON ga.id = g.area_id
"""


def _attendant_out(row: dict) -> dict:
    return {"id": row["id"], "full_name": row["full_name"], "phone": row["phone"],
            "is_active": bool(row["is_active"]), "nid_no": row["nid_no"],
            "address": row["address"], "shift": row["shift"],
            "gate_id": row["gate_id"], "gate_name": row["gate_name"],
            "gate_kind": row["gate_kind"], "gate_area": row["gate_area"],
            "created_at": as_utc(row["created_at"]),
            "entries_today": int(row["entries_today"] or 0),
            "exits_today": int(row["exits_today"] or 0),
            "last_activity": as_utc(row["last_activity"])}


def _day_start() -> datetime:
    """Start of 'today' for the counts (Dhaka is UTC+6)."""
    local = utcnow() + timedelta(hours=6)
    return local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=6)


def _load_attendant(cursor, attendant_id: int, host_id: int) -> dict:
    day = _day_start()
    cursor.execute(ATTENDANT_SELECT + " WHERE a.user_id = %s AND a.host_id = %s",
                   (day, day, attendant_id, host_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Attendant not found.")
    return row


def _phone_taken(cursor, phone_key: str, except_id: int | None = None) -> bool:
    cursor.execute("SELECT user_id FROM attendants WHERE phone_key = %s AND user_id <> %s",
                   (phone_key, except_id or 0))
    return cursor.fetchone() is not None


PHONE_TAKEN = "Another attendant already signs in with this phone number."


def _activity(cursor, host_id: int, limit: int = 30, area_id: int | None = None) -> list[dict]:
    sql = """
        SELECT p.id, p.vehicle_plate, p.entry_at, p.exit_at, p.booking_id,
               s.code AS slot_code, ar.name AS area,
               ue.full_name AS entry_by_name, ux.full_name AS exit_by_name,
               p.entry_by, p.exit_by, eg.name AS entry_gate_name, xg.name AS exit_gate_name
        FROM parking_sessions p
        JOIN slots s ON s.id = p.slot_id JOIN parking_areas ar ON ar.id = s.area_id
        LEFT JOIN users ue ON ue.id = p.entry_by
        LEFT JOIN users ux ON ux.id = p.exit_by
        LEFT JOIN gates eg ON eg.id = p.entry_gate_id
        LEFT JOIN gates xg ON xg.id = p.exit_gate_id
        WHERE s.host_id = %s"""
    params: list = [host_id]
    if area_id is not None:  # an attendant only sees the area of their gate
        sql += " AND s.area_id = %s"
        params.append(area_id)
    cursor.execute(sql + """
        ORDER BY GREATEST(p.entry_at, COALESCE(p.exit_at, p.entry_at)) DESC, p.id DESC
        LIMIT %s""", tuple(params + [limit]))
    out = []
    for row in cursor.fetchall():
        def who(name, user_id):
            return name or ("Removed attendant" if user_id else None)
        out.append({"id": row["id"], "vehicle_plate": row["vehicle_plate"],
                    "slot_code": row["slot_code"], "area": row["area"],
                    "booking_id": row["booking_id"],
                    "entry_at": as_utc(row["entry_at"]), "exit_at": as_utc(row["exit_at"]),
                    "entry_by": who(row["entry_by_name"], row["entry_by"]),
                    "exit_by": who(row["exit_by_name"], row["exit_by"]),
                    "entry_gate": row["entry_gate_name"], "exit_gate": row["exit_gate_name"]})
    return out


@host_router.get("")
def list_attendants(host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        day = _day_start()
        cursor.execute(ATTENDANT_SELECT + " WHERE a.host_id = %s ORDER BY u.full_name, u.id",
                       (day, day, host["id"]))
        attendants = [_attendant_out(row) for row in cursor.fetchall()]
        cursor.execute("""SELECT COUNT(*) AS n FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
                          WHERE s.host_id = %s AND p.exit_at IS NULL""", (host["id"],))
        parked_now = int(cursor.fetchone()["n"])
        return {"attendants": attendants, "activity": _activity(cursor, host["id"]),
                "parked_now": parked_now, "shifts": list(SHIFTS),
                "gates": list_host_gates(cursor, host["id"])}
    finally:
        cursor.close()
        db.close()


@host_router.post("", status_code=201)
def create_attendant(payload: AttendantCreate, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        if _phone_taken(cursor, payload.phone):
            raise HTTPException(status_code=409, detail=PHONE_TAKEN)
        if payload.gate_id is not None:
            check_gate_owned(cursor, payload.gate_id, host["id"])
        now = utcnow()
        # users.email is required and unique; attendants sign in by phone, so
        # they get a private placeholder address nobody uses.
        email = f"attendant-{secrets.token_hex(8)}@staff.parkinglagbe.invalid"
        cursor.execute("""INSERT INTO users (full_name, email, phone, password_hash, account_role, created_at)
                          VALUES (%s, %s, %s, %s, 'attendant', %s)""",
                       (payload.full_name, email, payload.phone, hash_password(payload.password), now))
        user_id = cursor.lastrowid
        cursor.execute("""INSERT INTO attendants (user_id, host_id, phone_key, nid_no, address, shift,
                                                  gate_id, created_at, updated_at)
                          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                       (user_id, host["id"], payload.phone, payload.nid_no, payload.address,
                        payload.shift, payload.gate_id, now, now))
        db.commit()
        return {"attendant": _attendant_out(_load_attendant(cursor, user_id, host["id"]))}
    except Exception as exc:
        db.rollback()
        if getattr(exc, "errno", None) == 1062:  # two hosts adding the same phone at once
            raise HTTPException(status_code=409, detail=PHONE_TAKEN) from exc
        raise
    finally:
        cursor.close()
        db.close()


@host_router.put("/{attendant_id}")
def update_attendant(attendant_id: int, payload: AttendantUpdate, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _load_attendant(cursor, attendant_id, host["id"])
        if _phone_taken(cursor, payload.phone, attendant_id):
            raise HTTPException(status_code=409, detail=PHONE_TAKEN)
        if payload.gate_id is not None:
            check_gate_owned(cursor, payload.gate_id, host["id"])
        now = utcnow()
        cursor.execute("UPDATE users SET full_name = %s, phone = %s, is_active = %s WHERE id = %s",
                       (payload.full_name, payload.phone, payload.is_active, attendant_id))
        if payload.new_password:
            cursor.execute("UPDATE users SET password_hash = %s WHERE id = %s",
                           (hash_password(payload.new_password), attendant_id))
        cursor.execute("""UPDATE attendants SET phone_key = %s, nid_no = %s, address = %s, shift = %s,
                                                gate_id = %s, updated_at = %s WHERE user_id = %s""",
                       (payload.phone, payload.nid_no, payload.address, payload.shift, payload.gate_id,
                        now, attendant_id))
        if payload.new_password or not payload.is_active:
            cursor.execute("DELETE FROM auth_sessions WHERE user_id = %s", (attendant_id,))
        db.commit()
        return {"attendant": _attendant_out(_load_attendant(cursor, attendant_id, host["id"]))}
    except Exception as exc:
        db.rollback()
        if getattr(exc, "errno", None) == 1062:
            raise HTTPException(status_code=409, detail=PHONE_TAKEN) from exc
        raise
    finally:
        cursor.close()
        db.close()


@host_router.delete("/{attendant_id}", status_code=204)
def remove_attendant(attendant_id: int, host: CurrentHost) -> Response:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _load_attendant(cursor, attendant_id, host["id"])
        # Their entries/exits stay in the log ("Removed attendant").
        cursor.execute("DELETE FROM users WHERE id = %s AND account_role = 'attendant'", (attendant_id,))
        db.commit()
        return Response(status_code=204)
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Attendant sign-in (phone + password)
# ---------------------------------------------------------------------------


class AttendantLogin(BaseModel):
    phone: str = Field(min_length=1, max_length=30)
    password: str = Field(min_length=1, max_length=200)


@login_router.post("/attendant-login")
def attendant_login(payload: AttendantLogin, request: Request, response: Response) -> dict:
    try:
        phone = clean_bd_mobile(payload.phone)
    except ValueError:
        raise HTTPException(status_code=401, detail=BAD_LOGIN) from None
    if len(payload.password.encode("utf-8")) > 72:
        raise HTTPException(status_code=401, detail=BAD_LOGIN)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT u.id, u.full_name, u.email, u.phone, u.account_role AS role, u.is_active,
                   u.password_hash, h.is_active AS host_active
            FROM attendants a JOIN users u ON u.id = a.user_id JOIN users h ON h.id = a.host_id
            WHERE a.phone_key = %s AND u.account_role = 'attendant'""", (phone,))
        user = cursor.fetchone()
        if (not user or not user["is_active"] or not user["host_active"]
                or not verify_password(payload.password, user["password_hash"])):
            raise HTTPException(status_code=401, detail=BAD_LOGIN)
        _new_session(db, response, user["id"], request)
        db.commit()
        return {"user": {k: v for k, v in public_user(user).items() if k != "email"}}
    except HTTPException:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Attendant: entry / exit
# ---------------------------------------------------------------------------


def current_attendant(user: Annotated[dict, Depends(require_roles("attendant"))]) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT a.host_id, a.shift, h.full_name AS host_name, h.is_active AS host_active,
                                 g.id AS gate_id, g.name AS gate_name, g.kind AS gate_kind,
                                 g.is_active AS gate_active, g.area_id AS gate_area_id, ga.name AS gate_area
                          FROM attendants a JOIN users h ON h.id = a.host_id
                          LEFT JOIN gates g ON g.id = a.gate_id AND g.host_id = a.host_id
                          LEFT JOIN parking_areas ga ON ga.id = g.area_id
                          WHERE a.user_id = %s""", (user["id"],))
        row = cursor.fetchone()
    finally:
        cursor.close()
        db.close()
    if row is None or not row["host_active"]:
        raise HTTPException(status_code=403, detail="Your attendant account is not linked to an active host.")
    return {**user, "host_id": row["host_id"], "host_name": row["host_name"], "shift": row["shift"],
            "gate_id": row["gate_id"], "gate_name": row["gate_name"], "gate_kind": row["gate_kind"],
            "gate_active": bool(row["gate_active"]) if row["gate_id"] else False,
            "gate_area_id": row["gate_area_id"], "gate_area": row["gate_area"]}


CurrentAttendant = Annotated[dict, Depends(current_attendant)]

PLURAL = {"entry": "entries", "exit": "exits"}


def _require_gate(att: dict, action: str) -> None:
    """The attendant must work at an active gate that allows this action ("entry" or "exit")."""
    if att.get("gate_id") is None:
        raise HTTPException(status_code=409, detail=(
            "You are not assigned to a gate yet. Ask your host to choose your gate."))
    if not att.get("gate_active"):
        raise HTTPException(status_code=409, detail=(
            f"Your gate ({att['gate_name']}) is turned off. Ask your host to turn it on."))
    if not kind_allows(att["gate_kind"], action):
        other = "exit" if action == "entry" else "entry"
        raise HTTPException(status_code=409, detail=(
            f"{att['gate_name']} is an {other}-only gate. Log {PLURAL[action]} at an {action} gate."))


def _attendant_info(att: dict) -> dict:
    gate = None
    if att.get("gate_id") is not None:
        gate = {"id": att["gate_id"], "name": att["gate_name"], "kind": att["gate_kind"],
                "area": att["gate_area"], "is_active": att["gate_active"],
                "can_enter": att["gate_active"] and kind_allows(att["gate_kind"], "entry"),
                "can_exit": att["gate_active"] and kind_allows(att["gate_kind"], "exit")}
    return {"full_name": att["full_name"], "phone": att["phone"], "shift": att["shift"],
            "host_name": att["host_name"], "gate": gate}


class EntryIn(BaseModel):
    slot_id: int = Field(gt=0)
    vehicle_plate: str = Field(min_length=1, max_length=40)
    entry_type: Literal["booking", "walk_in"] | None = None
    booking_id: int | None = Field(default=None, gt=0)
    expected_duration_minutes: int | None = Field(default=None, ge=15, le=720)
    entry_payment_received: bool = False

    @field_validator("vehicle_plate")
    @classmethod
    def _plate(cls, value: str) -> str:
        return clean_plate(value)


@attendant_router.get("/walk-in-quote")
def walk_in_quote(att: CurrentAttendant, slot_id: int = Query(gt=0),
                  expected_duration_minutes: int = Query(ge=15, le=720),
                  vehicle_plate: str | None = Query(None, max_length=40)) -> dict:
    _require_gate(att, "entry")
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT id, area_id, slot_type, status, hourly_rate
                          FROM slots WHERE id = %s AND host_id = %s""",
                       (slot_id, att["host_id"]))
        slot = cursor.fetchone()
        if slot is None or slot["area_id"] != att["gate_area_id"]:
            raise HTTPException(status_code=404, detail="Choose a slot at your assigned gate.")
        if slot["status"] != "active":
            raise HTTPException(status_code=409, detail="This slot is in maintenance.")
        now = utcnow()
        expected_exit_at = now + timedelta(minutes=expected_duration_minutes)
        cursor.execute("SELECT 1 FROM parking_sessions WHERE slot_id = %s AND exit_at IS NULL", (slot_id,))
        if cursor.fetchone():
            raise HTTPException(status_code=409, detail="This slot is already occupied.")
        cursor.execute("""SELECT 1 FROM bookings WHERE slot_id = %s
                          AND status IN ('pending', 'confirmed')
                          AND start_at < %s AND end_at > %s LIMIT 1""",
                       (slot_id, expected_exit_at, now))
        if cursor.fetchone():
            raise HTTPException(status_code=409, detail="This slot is reserved during the expected walk-in stay.")
        from backend.app.members.member_4_payments import walkin_fee_for_window
        amount = walkin_fee_for_window(cursor, vehicle_plate or "", slot["slot_type"],
                                       slot["hourly_rate"], now, expected_exit_at)
        return {"amount": float(amount), "currency": "BDT",
                "expected_duration_minutes": expected_duration_minutes}
    finally:
        cursor.close()
        db.close()


@attendant_router.post("/recognize-plate")
async def recognize_plate(att: CurrentAttendant, image: UploadFile = File(...)) -> dict:
    """Recognize a gate photo without exposing the Plate Recognizer token to browsers."""
    # Only attendants assigned to a working gate may request a plate scan.
    if not att.get("gate_id") or not att.get("gate_active"):
        raise HTTPException(status_code=403, detail="You need an active assigned gate to recognize a plate.")

    # The provider token stays on the server; it is never sent to browser code.
    token = os.getenv("PLATE_RECOGNIZER_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="Plate recognition is not configured. Add PLATE_RECOGNIZER_TOKEN to backend/.env.")

    # Validate the upload before sending it to the hosted recognition service.
    if not image.content_type or not image.content_type.startswith("image/"):
        raise HTTPException(status_code=415, detail="Upload a JPG, PNG, or other supported image.")
    image_bytes = await image.read(MAX_PLATE_IMAGE_BYTES + 1)
    if not image_bytes:
        raise HTTPException(status_code=400, detail="The selected image is empty.")
    if len(image_bytes) > MAX_PLATE_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="The image must be 3 MB or smaller.")

    # Send the image and token to Plate Recognizer from the backend.
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                PLATE_RECOGNIZER_URL,
                headers={"Authorization": f"Token {token}"},
                files={"upload": (image.filename or "plate-image", image_bytes, image.content_type)},
            )
        response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Plate recognition timed out. Try again or enter the plate manually.") from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=502, detail="Plate recognition service rejected the request. Check its token and try again.") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Plate recognition service is unavailable. Try again or enter the plate manually.") from exc
    try:
        result = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Plate recognition returned an invalid response.") from exc
    detections = result.get("results") or []
    if not detections or not detections[0].get("plate"):
        raise HTTPException(status_code=422, detail=(
            "No plate was recognized. Snapshot may not read Bengali-script plates; enter the English plate manually or try a clearer photo."))
    # Use the strongest detection and normalize it like a manually entered plate.
    best = max(detections, key=lambda item: item.get("score", 0))
    try:
        plate = clean_plate(best["plate"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The recognized text is not a valid plate. Enter it manually.") from exc
    region = best.get("region") or {}
    region_code = None
    if isinstance(region, dict):
        region_code = region.get("code")

    return {
        "plate": plate,
        "confidence": best.get("score"),
        "region": region_code,
    }


def _parked_out(row: dict) -> dict:
    """Format one active session and calculate its current overstay duration."""
    expected_end = row.get("booking_end") or row.get("expected_exit_at")
    current_time = utcnow()
    return {
        "id": row["id"],
        "slot_id": row["slot_id"],
        "slot_code": row["slot_code"],
        "vehicle_plate": row["vehicle_plate"],
        "booking_id": row["booking_id"],
        "entry_at": as_utc(row["entry_at"]),
        "entry_by": row.get("entry_by_name"),
        "booking_end": as_utc(expected_end),
        "overstay_minutes": overstay_minutes(current_time, expected_end),
    }


@attendant_router.get("/overview")
def overview(att: CurrentAttendant) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        now = utcnow()
        host_id = att["host_id"]
        info = _attendant_info(att)
        area_id = att.get("gate_area_id")
        if area_id is None:  # no gate yet: nothing to show until the host assigns one
            return {"attendant": info, "gate": None, "slots": [], "parked": [], "arrivals": [], "recent": []}
        cursor.execute("""
            SELECT p.id, p.slot_id, s.code AS slot_code, p.vehicle_plate, p.booking_id, p.entry_at,
                   p.expected_exit_at, u.full_name AS entry_by_name, b.end_at AS booking_end
            FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
            LEFT JOIN users u ON u.id = p.entry_by
            LEFT JOIN bookings b ON b.id = p.booking_id
            WHERE s.host_id = %s AND s.area_id = %s AND p.exit_at IS NULL
            ORDER BY p.entry_at""", (host_id, area_id))
        parked = [_parked_out(row) for row in cursor.fetchall()]
        parked_by_slot = {p["slot_id"]: p for p in parked}

        cursor.execute("""
            SELECT b.id, b.slot_id, s.code AS slot_code, b.vehicle_plate, b.start_at, b.end_at, b.status
            FROM bookings b JOIN slots s ON s.id = b.slot_id
            WHERE s.host_id = %s AND s.area_id = %s AND b.status IN ('pending', 'confirmed')
              AND b.end_at > %s AND b.start_at < %s
              AND NOT EXISTS (SELECT 1 FROM parking_sessions p WHERE p.booking_id = b.id)
            ORDER BY b.start_at LIMIT 50""", (host_id, area_id, now, now + timedelta(hours=12)))
        arrivals = [{"id": r["id"], "slot_id": r["slot_id"], "slot_code": r["slot_code"],
                     "vehicle_plate": r["vehicle_plate"], "status": r["status"],
                     "start_at": as_utc(r["start_at"]), "end_at": as_utc(r["end_at"])}
                    for r in cursor.fetchall()]
        booked_now = {}
        for a in arrivals:
            if a["start_at"].replace(tzinfo=None) <= now + ENTRY_GRACE and a["slot_id"] not in booked_now:
                booked_now[a["slot_id"]] = a

        cursor.execute("""
            SELECT s.id, s.code, ar.name AS area, s.floor, s.slot_type, s.status
            FROM slots s JOIN parking_areas ar ON ar.id = s.area_id
            WHERE s.host_id = %s AND s.area_id = %s ORDER BY ar.name, s.code""", (host_id, area_id))
        slots = []
        for s in cursor.fetchall():
            if s["status"] != "active":
                state = "maintenance"
            elif s["id"] in parked_by_slot:
                state = "occupied"
            elif s["id"] in booked_now:
                state = "booked"
            else:
                state = "free"
            slots.append({"id": s["id"], "code": s["code"], "area": s["area"], "floor": s["floor"],
                          "type": s["slot_type"], "state": state,
                          "parked": parked_by_slot.get(s["id"]), "booking": booked_now.get(s["id"])})

        return {"attendant": info, "gate": info["gate"],
                "slots": slots, "parked": parked, "arrivals": arrivals,
                "recent": [r for r in _activity(cursor, host_id, 15, area_id) if r["exit_at"]]}
    finally:
        cursor.close()
        db.close()


@attendant_router.post("/entry", status_code=201)
def record_entry(payload: EntryIn, att: CurrentAttendant) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _require_gate(att, "entry")
        cursor.execute("""SELECT id, code, status, area_id, slot_type, hourly_rate
                          FROM slots WHERE id = %s AND host_id = %s FOR UPDATE""",
                       (payload.slot_id, att["host_id"]))
        slot = cursor.fetchone()
        if slot is None:
            raise HTTPException(status_code=404, detail="Slot not found among your host's slots.")
        if slot["area_id"] != att["gate_area_id"]:
            raise HTTPException(status_code=409, detail=(
                f"Slot {slot['code']} is not in {att['gate_area']}, where your gate is."))
        if slot["status"] != "active":
            raise HTTPException(status_code=409, detail=f"Slot {slot['code']} is in maintenance.")
        cursor.execute("SELECT vehicle_plate FROM parking_sessions WHERE slot_id = %s AND exit_at IS NULL",
                       (slot["id"],))
        taken = cursor.fetchone()
        if taken:
            raise HTTPException(status_code=409, detail=(
                f"{taken['vehicle_plate']} is already parked in slot {slot['code']}. "
                "Record its exit first."))
        key = plate_key(payload.vehicle_plate)
        cursor.execute("""SELECT s.code FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
                          WHERE p.exit_at IS NULL
                            AND REPLACE(REPLACE(UPPER(p.vehicle_plate), ' ', ''), '-', '') = %s""", (key,))
        elsewhere = cursor.fetchone()
        if elsewhere:
            raise HTTPException(status_code=409, detail=(
                f"{payload.vehicle_plate} is already parked in slot {elsewhere['code']}."))

        now = utcnow()
        cursor.execute(f"""SELECT b.id, b.vehicle_plate, b.status, b.end_at, {BOOKING_PLATE_KEY} AS k
                           FROM bookings b
                           WHERE b.slot_id = %s AND b.status IN ('pending', 'confirmed')
                             AND b.start_at <= %s AND b.end_at > %s
                           ORDER BY b.start_at""", (slot["id"], now + ENTRY_GRACE, now))
        bookings = cursor.fetchall()

        # Match the entered plate to an active booking for this slot and time.
        booking = None
        for candidate in bookings:
            if candidate["k"] == key:
                booking = candidate
                break

        if payload.entry_type == "booking":
            if payload.booking_id is None:
                raise HTTPException(status_code=422, detail="Choose the app booking for this arrival.")

            # The attendant's selected booking must belong to the active list.
            booking = None
            for candidate in bookings:
                if candidate["id"] == payload.booking_id:
                    booking = candidate
                    break

            if booking is None:
                raise HTTPException(status_code=409, detail="That booking is not active for this slot and arrival time.")
            if booking["k"] != key:
                raise HTTPException(status_code=409, detail="The scanned plate does not match the selected app booking.")
        elif payload.entry_type == "walk_in":
            if payload.booking_id is not None:
                raise HTTPException(status_code=422, detail="A walk-in cannot be linked to an app booking.")
            booking = None
        if booking and booking["status"] != "confirmed":
            raise HTTPException(status_code=409, detail=(
                f"Booking #{booking['id']} for {payload.vehicle_plate} is not paid yet. "
                "The driver must pay before parking."))
        if payload.entry_type is None and booking is None and bookings:
            other = bookings[0]
            raise HTTPException(status_code=409, detail=(
                f"Slot {slot['code']} is booked for {other['vehicle_plate']} right now. "
                "Use another slot."))

        expected_exit_at = None
        if booking is None:
            if payload.expected_duration_minutes is None:
                raise HTTPException(status_code=422, detail="Choose how long the walk-in expects to stay.")
            if not payload.entry_payment_received:
                raise HTTPException(status_code=422, detail="Collect the displayed walk-in fee before recording entry.")
            expected_exit_at = now + timedelta(minutes=payload.expected_duration_minutes)
            cursor.execute("""SELECT 1 FROM bookings WHERE slot_id = %s
                              AND status IN ('pending', 'confirmed')
                              AND start_at < %s AND end_at > %s LIMIT 1""",
                           (slot["id"], expected_exit_at, now))
            if cursor.fetchone():
                raise HTTPException(status_code=409, detail=(
                    f"Slot {slot['code']} is reserved during the expected walk-in stay. Choose another slot."))
        elif payload.entry_payment_received:
            raise HTTPException(status_code=422, detail="App bookings are already paid; entry cash is for walk-ins only.")
        booking_id = None
        if booking is not None:
            booking_id = booking["id"]

        cursor.execute("""INSERT INTO parking_sessions (booking_id, slot_id, vehicle_plate, entry_at,
                                                        expected_exit_at, status, entry_by, entry_gate_id, gate)
                          VALUES (%s, %s, %s, %s, %s, 'active', %s, %s, %s)""",
                       (booking_id, slot["id"], payload.vehicle_plate, now, expected_exit_at,
                        att["id"], att["gate_id"], gate_label(att["gate_name"], None)))
        session_id = cursor.lastrowid
        upfront_fee = None
        if booking is None:
            from backend.app.members.member_4_payments import new_tran_id, record_payment, walkin_fee_for_window
            upfront_fee = walkin_fee_for_window(cursor, payload.vehicle_plate, slot["slot_type"],
                                                slot["hourly_rate"], now, expected_exit_at)
            cursor.execute("SELECT user_id FROM vehicles WHERE plate_key = %s", (key,))
            owner = cursor.fetchone()
            record_payment(cursor, tran_id=new_tran_id("walkin", session_id),
                           user_id=owner["user_id"] if owner else None,
                           kind="walkin", ref_id=session_id, amount=upfront_fee,
                           method="Cash", gateway="cash", status="paid", recorded_by=att["id"])
        db.commit()
        booking_end = None
        if booking is not None:
            booking_end = as_utc(booking["end_at"])
        else:
            booking_end = as_utc(expected_exit_at)

        session_data = {
            "id": session_id,
            "slot_id": slot["id"],
            "slot_code": slot["code"],
            "vehicle_plate": payload.vehicle_plate,
            "booking_id": booking_id,
            "walk_in": booking is None,
            "entry_at": as_utc(now),
            "gate": att["gate_name"],
            "upfront_fee": float(upfront_fee) if upfront_fee is not None else None,
            "currency": "BDT",
            "booking_end": booking_end,
            "expected_exit_at": as_utc(expected_exit_at),
        }
        return {"session": session_data}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@attendant_router.post("/exit/{session_id}")
def record_exit(session_id: int, att: CurrentAttendant) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _require_gate(att, "exit")
        cursor.execute("""SELECT p.id, p.vehicle_plate, p.entry_at, p.exit_at, p.gate, s.code AS slot_code,
                                 s.area_id, p.expected_exit_at, b.end_at AS booking_end, eg.name AS entry_gate_name
                          FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
                          LEFT JOIN bookings b ON b.id = p.booking_id
                          LEFT JOIN gates eg ON eg.id = p.entry_gate_id
                          WHERE p.id = %s AND s.host_id = %s FOR UPDATE""",
                       (session_id, att["host_id"]))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Parked vehicle not found.")
        if row["area_id"] != att["gate_area_id"]:
            raise HTTPException(status_code=409, detail=(
                f"{row['vehicle_plate']} is parked outside {att['gate_area']}, where your gate is."))
        if row["exit_at"] is not None:
            raise HTTPException(status_code=409, detail=f"{row['vehicle_plate']} has already left.")
        now = utcnow()
        # parking_sessions.gate shows the entry gate, or "entry -> exit" when they differ.
        label = gate_label(row["entry_gate_name"] or row["gate"], att["gate_name"])
        cursor.execute("""UPDATE parking_sessions SET exit_at = %s, status = 'completed', exit_by = %s,
                                                      exit_gate_id = %s, gate = %s
                          WHERE id = %s AND exit_at IS NULL""",
                       (now, att["id"], att["gate_id"], label, session_id))
        db.commit()

        # Calculate the displayed stay and overstay only. Fine creation remains
        # in Member 4's existing exit/fine workflow.
        expected_end = row["booking_end"] or row["expected_exit_at"]
        session_data = {
            "id": row["id"],
            "vehicle_plate": row["vehicle_plate"],
            "slot_code": row["slot_code"],
            "entry_at": as_utc(row["entry_at"]),
            "exit_at": as_utc(now),
            "gate": att["gate_name"],
            "stay_minutes": stay_minutes(row["entry_at"], now),
            "overstay_minutes": overstay_minutes(now, expected_end),
        }
        return {"session": session_data}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()



@attendant_router.get("/gate-history")
def my_gate_history(
    att: CurrentAttendant,
    start: str | None = Query(None, max_length=10, description="First day, YYYY-MM-DD (Dhaka time)"),
    end: str | None = Query(None, max_length=10, description="Last day, YYYY-MM-DD (Dhaka time)"),
) -> dict:
    """The vehicles logged at this attendant's own gate, with fee and overstay."""
    if att.get("gate_id") is None:
        raise HTTPException(status_code=409, detail=(
            "You are not assigned to a gate yet. Ask your host to choose your gate."))
    try:
        start_utc, end_utc = dhaka_range(start, end)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        gate = {"id": att["gate_id"], "name": att["gate_name"], "kind": att["gate_kind"],
                "area": att["gate_area"], "is_active": att["gate_active"]}
        return gate_history(db, cursor, gate, att["host_id"], start_utc, end_utc)
    finally:
        cursor.close()
        db.close()

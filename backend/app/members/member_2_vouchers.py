"""Humaira Fairuj (23201567) · Member 2: discount vouchers.

Discount Voucher Management (host and driver)
    Host (role "host")
        GET    /api/v1/host/vouchers              my vouchers with how often each was used
        POST   /api/v1/host/vouchers              create (code, discount type and value,
                                                  validity period, vehicle types, on/off)
        PUT    /api/v1/host/vouchers/{id}         edit
        PATCH  /api/v1/host/vouchers/{id}/status  activate / deactivate
        DELETE /api/v1/host/vouchers/{id}         delete (bookings that used it keep their discount)

    Driver (role "driver")
        GET    /api/v1/vouchers/available         vouchers drivers can use right now
        POST   /api/v1/vouchers/check             preview: is this code valid for this vehicle,
                                                  slot and time, and what is the new total?
        GET    /api/v1/vouchers/bookings/{id}     fee of one of my bookings (with any voucher)
        POST   /api/v1/vouchers/bookings/{id}     apply a voucher to my unpaid pending booking
        DELETE /api/v1/vouchers/bookings/{id}     take the voucher off it again

    A voucher can cover all of the host's slots or only the slots the host
    picks (voucher_slots); drivers see exactly where each one works.
    A voucher belongs to the host who made it, so it only works on that host's
    slots. It applies when it is turned on, the current time is inside its
    validity period, and the vehicle type is one it allows (none chosen = all).
    Discount types: "percent" (1-100 % of the fee) or "fixed" (BDT off, never
    more than the fee).

    Pre-booking (Member 1, POST /api/v1/prebook) takes an optional voucher_code
    and calls apply_voucher() on the server, so the discount cannot be faked in
    the browser. The discounted fee is what gets stored and charged; the code,
    original fee and discount are kept in booking_vouchers for the payment
    history and receipt (Member 4). A booking the voucher covers in full is
    confirmed at once (payment method "Voucher").

    Bookings made elsewhere (Member 3's booking page, auto-assign above) have
    no stored fee until they are paid. A voucher put on such a booking is kept in
    booking_vouchers; Member 1's _legacy_fee() calls booking_voucher_fee() so the
    fee shown and charged is the discounted one. If Member 3's page moves the
    booking to another host's slot, booking_slot_changed() takes the voucher off.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator, model_validator

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import CurrentDriver, CurrentHost
from backend.app.members.member_3 import SlotType, normalize_datetime
from backend.app.members.member_2 import (
    address_label, DUPLICATE_KEY, slot_takes, slot_types_text, slot_vehicle_types,
)
from backend.app.members.member_2_places import normalize_place


# ===========================================================================
# Discount Voucher Management
# ===========================================================================
# Member 1's pre-booking module imports this file, so its helpers are loaded
# when first needed (a normal import at the top would be circular).


def _m1():
    from backend.app.members import member_1
    return member_1


voucher_host_router = APIRouter(prefix="/api/v1/host/vouchers", tags=["member 2: vouchers"])
voucher_driver_router = APIRouter(prefix="/api/v1/vouchers", tags=["member 2: vouchers"])

CENT = Decimal("0.01")
CODE_TAKEN = "This voucher code is already used. Choose another code."


# ---------------------------------------------------------------------------
# Schema (idempotent; called on startup after bookings and users exist)
# ---------------------------------------------------------------------------


def ensure_voucher_schema() -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""CREATE TABLE IF NOT EXISTS vouchers (
            id INT AUTO_INCREMENT PRIMARY KEY, host_id INT NOT NULL,
            code VARCHAR(20) NOT NULL UNIQUE,
            discount_type VARCHAR(10) NOT NULL, discount_value DECIMAL(10,2) NOT NULL,
            vehicle_types VARCHAR(60) NOT NULL DEFAULT '',
            valid_from DATETIME NOT NULL, valid_until DATETIME NOT NULL,
            is_active TINYINT(1) NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
            INDEX ix_vouchers_host (host_id),
            FOREIGN KEY (host_id) REFERENCES users(id) ON DELETE CASCADE)""")
        # The slots a voucher covers. No rows = every slot of the host who made it.
        cursor.execute("""CREATE TABLE IF NOT EXISTS voucher_slots (
            voucher_id INT NOT NULL, slot_id INT NOT NULL,
            PRIMARY KEY (voucher_id, slot_id),
            INDEX ix_voucher_slots_slot (slot_id),
            FOREIGN KEY (voucher_id) REFERENCES vouchers(id) ON DELETE CASCADE,
            FOREIGN KEY (slot_id) REFERENCES slots(id) ON DELETE CASCADE)""")
        # What a booking actually got, kept even if the voucher is edited or deleted.
        cursor.execute("""CREATE TABLE IF NOT EXISTS booking_vouchers (
            booking_id INT PRIMARY KEY, voucher_id INT NULL, code VARCHAR(20) NOT NULL,
            discount_type VARCHAR(10) NOT NULL, discount_value DECIMAL(10,2) NOT NULL,
            original_amount DECIMAL(10,2) NOT NULL, discount_amount DECIMAL(10,2) NOT NULL,
            applied_at DATETIME NOT NULL,
            INDEX ix_booking_vouchers_voucher (voucher_id),
            FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE,
            FOREIGN KEY (voucher_id) REFERENCES vouchers(id) ON DELETE SET NULL)""")
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Pure helpers (unit tested in backend/tests/test_vouchers.py)
# ---------------------------------------------------------------------------


def clean_code(raw: str) -> str:
    """Voucher code: upper case, no spaces, 3-20 letters, digits or '-'."""
    code = "".join(str(raw).upper().split())
    if not re.fullmatch(r"[A-Z0-9-]{3,20}", code) or not re.search(r"[A-Z0-9]", code):
        raise ValueError("Use 3-20 letters, digits or '-' for the voucher code (e.g. EID25).")
    return code


def compute_discount(amount: Decimal, discount_type: str, value: Decimal) -> tuple[Decimal, Decimal]:
    """(discount, new total) for a fee. The discount never exceeds the fee."""
    amount = Decimal(str(amount)).quantize(CENT, ROUND_HALF_UP)
    value = Decimal(str(value))
    if discount_type == "percent":
        discount = (amount * value / 100).quantize(CENT, ROUND_HALF_UP)
    else:
        discount = value.quantize(CENT, ROUND_HALF_UP)
    discount = min(discount, amount)
    return discount, amount - discount


ALL_TYPES = frozenset(t.value for t in SlotType)


def split_types(stored: str | None) -> list[str]:
    """Stored "Bike,Car" -> ["Bike", "Car"]. Empty means every vehicle type, and so
    does a voucher with every type ticked (saved before that was normalised): both
    come back as [] so every page shows "All types"."""
    types = [t for t in (stored or "").split(",") if t]
    return [] if ALL_TYPES <= set(types) else types


def voucher_state(voucher: dict, now: datetime) -> str:
    """active / inactive (turned off) / scheduled (not started) / expired."""
    if not voucher["is_active"]:
        return "inactive"
    if now < voucher["valid_from"]:
        return "scheduled"
    if now > voucher["valid_until"]:
        return "expired"
    return "active"


def voucher_covers(voucher_host_id: int, voucher_slot_ids, slot_host_id: int | None,
                   slot_id: int | None) -> bool:
    """Is this slot one the voucher works at? Only the issuing host's slots,
    and of those only the picked ones when the host picked any."""
    if slot_host_id is None or int(slot_host_id) != int(voucher_host_id):
        return False
    picked = {int(s) for s in (voucher_slot_ids or ())}
    return not picked or (slot_id is not None and int(slot_id) in picked)


def voucher_problem(voucher: dict, now: datetime, vehicle_type: str, slot_host_id: int | None,
                    slot_id: int | None = None) -> str | None:
    """Why this voucher cannot be used for this booking, or None if it can.
    voucher["slot_ids"] (optional) = the slots the host picked for it."""
    code = voucher["code"]
    if not voucher_covers(voucher["host_id"], voucher.get("slot_ids"), slot_host_id, slot_id):
        return f"Voucher {code} cannot be used at this parking slot."
    state = voucher_state(voucher, now)
    if state == "inactive":
        return f"Voucher {code} is not active."
    if state == "scheduled":
        return f"Voucher {code} is not valid yet."
    if state == "expired":
        return f"Voucher {code} has expired."
    types = split_types(voucher["vehicle_types"])
    if types and vehicle_type not in types:
        return f"Voucher {code} is only for {', '.join(types)} vehicles."
    return None


def voucher_places(voucher: dict, host_slots: list[dict]) -> list[dict]:
    """The active slots a voucher works at, for showing drivers where to use it:
    the host's slots, only the picked ones if any were picked, and only slots
    of the vehicle types the voucher allows. host_slots rows need: id, host_id,
    code, slot_type, floor, area_id, area_name, road_no, building_name."""
    types = split_types(voucher.get("vehicle_types"))
    places = []
    for s in host_slots:
        if not voucher_covers(voucher["host_id"], voucher.get("slot_ids"), s["host_id"], s["id"]):
            continue
        takes = slot_vehicle_types(s)
        if types:  # only the slot's types the voucher allows
            takes = [t for t in takes if t in types]
            if not takes:
                continue
        places.append({"slot_id": s["id"], "code": s["code"], "area_id": s["area_id"], "area": s["area_name"],
                       "road_no": s.get("road_no"), "building_name": s.get("building_name"),
                       "floor": s["floor"], "type": " / ".join(takes), "types": takes,
                       "address": address_label(s["area_name"], s.get("road_no"), s.get("building_name"))})
    return sorted(places, key=lambda pl: (pl["area"].lower(), pl["code"]))


def discount_label(discount_type: str, value: Decimal | float) -> str:
    value = Decimal(str(value)).normalize()
    return f"{value:f}% off" if discount_type == "percent" else f"{_m1().CURRENCY} {value:f} off"


def _picked_slots(cursor, voucher_ids) -> dict[int, list[int]]:
    """voucher id -> the slot ids the host picked for it (missing = all their slots)."""
    ids = sorted({int(v) for v in voucher_ids})
    if not ids:
        return {}
    marks = ", ".join(["%s"] * len(ids))
    cursor.execute(f"SELECT voucher_id, slot_id FROM voucher_slots WHERE voucher_id IN ({marks})", tuple(ids))
    out: dict[int, list[int]] = {}
    for row in cursor.fetchall():
        row = _as_dict(cursor, row)
        out.setdefault(int(row["voucher_id"]), []).append(int(row["slot_id"]))
    return out


_HOST_SLOTS = """
    SELECT s.id, s.host_id, s.code, s.slot_type, s.vehicle_types, s.floor, s.road_no, s.building_name, s.status,
           a.id AS area_id, a.name AS area_name
    FROM slots s JOIN parking_areas a ON a.id = s.area_id
"""


def _active_slots_of(cursor, host_ids) -> list[dict]:
    hosts = sorted({int(h) for h in host_ids})
    if not hosts:
        return []
    marks = ", ".join(["%s"] * len(hosts))
    cursor.execute(_HOST_SLOTS + f""" WHERE s.status = 'active' AND a.is_active = 1
                   AND s.host_id IN ({marks}) ORDER BY a.name, s.code""", tuple(hosts))
    return [_as_dict(cursor, r) for r in cursor.fetchall()]


def _live_vouchers(cursor, now: datetime) -> list[dict]:
    """Vouchers drivers can use right now, each with its picked slot ids."""
    cursor.execute("""SELECT id, host_id, code, discount_type, discount_value, vehicle_types,
                             valid_from, valid_until, is_active
                      FROM vouchers
                      WHERE is_active = 1 AND valid_from <= %s AND valid_until >= %s
                      ORDER BY valid_until, code""", (now, now))
    vouchers = [_as_dict(cursor, r) for r in cursor.fetchall()]
    picked = _picked_slots(cursor, [v["id"] for v in vouchers])
    for v in vouchers:
        v["slot_ids"] = picked.get(int(v["id"]), [])
    return vouchers


def _host_names(cursor, host_ids) -> dict[int, str]:
    """host id -> the host's name, shown on the driver's voucher cards."""
    ids = sorted({int(h) for h in host_ids if h is not None})
    if not ids:
        return {}
    marks = ", ".join(["%s"] * len(ids))
    cursor.execute(f"SELECT id, full_name FROM users WHERE id IN ({marks})", tuple(ids))
    return {int(r["id"]): r["full_name"] for r in (_as_dict(cursor, x) for x in cursor.fetchall())}


def slot_discounts(cursor, slot_ids, vehicle_type: str) -> dict[int, list[dict]]:
    """slot id -> vouchers a driver could use there now for this vehicle type
    (shown on the auto-assign slot cards)."""
    ids = sorted({int(s) for s in slot_ids})
    if not ids:
        return {}
    marks = ", ".join(["%s"] * len(ids))
    cursor.execute(f"SELECT id, host_id FROM slots WHERE id IN ({marks})", tuple(ids))
    hosts = {int(r["id"]): r["host_id"] for r in (_as_dict(cursor, x) for x in cursor.fetchall())}
    now = utcnow()
    out: dict[int, list[dict]] = {}
    for v in _live_vouchers(cursor, now):
        for sid in ids:
            if voucher_problem(v, now, vehicle_type, hosts.get(sid), sid) is None:
                out.setdefault(sid, []).append(
                    {"code": v["code"], "label": discount_label(v["discount_type"], v["discount_value"])})
    return out


# ---------------------------------------------------------------------------
# Used by pre-booking (Member 1) and payments (Member 4)
# ---------------------------------------------------------------------------


def apply_voucher(cursor, raw_code: str, *, vehicle_type: str, slot_id: int, amount: Decimal) -> dict:
    """Check a voucher for a booking and work out the discount (raises 404/422)."""
    try:
        code = clean_code(raw_code)
    except ValueError:
        raise HTTPException(status_code=404, detail="Voucher code not found.") from None
    cursor.execute("""SELECT id, host_id, code, discount_type, discount_value, vehicle_types,
                             valid_from, valid_until, is_active
                      FROM vouchers WHERE code = %s""", (code,))
    voucher = cursor.fetchone()
    if voucher is None:
        raise HTTPException(status_code=404, detail="Voucher code not found.")
    voucher = _as_dict(cursor, voucher)
    voucher["slot_ids"] = _picked_slots(cursor, [voucher["id"]]).get(int(voucher["id"]), [])
    cursor.execute("SELECT host_id FROM slots WHERE id = %s", (slot_id,))
    slot = cursor.fetchone()
    slot_host = None if slot is None else (slot["host_id"] if isinstance(slot, dict) else slot[0])
    problem = voucher_problem(voucher, utcnow(), vehicle_type, slot_host, slot_id)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    original = Decimal(str(amount)).quantize(CENT, ROUND_HALF_UP)
    discount, total = compute_discount(original, voucher["discount_type"], voucher["discount_value"])
    return {"voucher_id": voucher["id"], "code": voucher["code"],
            "discount_type": voucher["discount_type"],
            "discount_value": Decimal(voucher["discount_value"]),
            "original_amount": original, "discount_amount": discount, "amount": total}


def record_booking_voucher(cursor, booking_id: int, applied: dict) -> None:
    cursor.execute("""INSERT INTO booking_vouchers (booking_id, voucher_id, code, discount_type,
                         discount_value, original_amount, discount_amount, applied_at)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                   (booking_id, applied["voucher_id"], applied["code"], applied["discount_type"],
                    applied["discount_value"], applied["original_amount"],
                    applied["discount_amount"], utcnow()))


def _as_dict(cursor, row) -> dict:
    return row if isinstance(row, dict) else dict(zip(cursor.column_names, row))


def booking_voucher_fee(cursor, row: dict, fee: dict | None) -> dict | None:
    """Fee of a booking with no stored fee yet, after its voucher (if any).

    Called from Member 1's _legacy_fee(). The discount is worked out again from
    the current fee (the time may have changed), and the saved snapshot follows.
    """
    if fee is None:
        return None
    cursor.execute("""SELECT discount_type, discount_value, original_amount, discount_amount
                      FROM booking_vouchers WHERE booking_id = %s""", (row["id"],))
    found = cursor.fetchone()
    if found is None:
        return fee
    voucher = _as_dict(cursor, found)
    original = Decimal(str(fee["amount"])).quantize(CENT, ROUND_HALF_UP)
    discount, total = compute_discount(original, voucher["discount_type"], voucher["discount_value"])
    if (Decimal(voucher["original_amount"]), Decimal(voucher["discount_amount"])) != (original, discount):
        cursor.execute("""UPDATE booking_vouchers SET original_amount = %s, discount_amount = %s
                          WHERE booking_id = %s""", (original, discount, row["id"]))
    row["voucher_original"], row["voucher_discount"] = original, discount  # for _view() in member_1
    return {**fee, "amount": float(total)}


def booking_slot_changed(cursor, booking_id: int, slot_id: int) -> None:
    """A booking moved to another slot: keep its voucher only if the voucher
    also covers the new slot (Member 3's change-booking route calls this)."""
    cursor.execute("""SELECT bv.original_amount, bv.voucher_id, v.host_id FROM booking_vouchers bv
                      LEFT JOIN vouchers v ON v.id = bv.voucher_id
                      WHERE bv.booking_id = %s""", (booking_id,))
    found = cursor.fetchone()
    if found is None:
        return
    voucher = _as_dict(cursor, found)
    cursor.execute("SELECT host_id FROM slots WHERE id = %s", (slot_id,))
    slot = _as_dict(cursor, cursor.fetchone())
    picked = _picked_slots(cursor, [voucher["voucher_id"]]).get(int(voucher["voucher_id"]), []) \
        if voucher["voucher_id"] is not None else []
    if voucher["host_id"] is not None and voucher_covers(voucher["host_id"], picked, slot["host_id"], slot_id):
        return
    cursor.execute("""UPDATE prebooking_details SET amount = %s
                      WHERE booking_id = %s AND payment_status = 'unpaid'""",
                   (voucher["original_amount"], booking_id))
    cursor.execute("DELETE FROM booking_vouchers WHERE booking_id = %s", (booking_id,))


# ---------------------------------------------------------------------------
# Host: manage vouchers
# ---------------------------------------------------------------------------


class VoucherIn(BaseModel):
    code: str = Field(max_length=40)
    discount_type: Literal["percent", "fixed"]
    discount_value: Decimal = Field(gt=0, le=100000, max_digits=8, decimal_places=2)
    valid_from: datetime
    valid_until: datetime
    vehicle_types: list[SlotType] = Field(default_factory=list)  # empty = every vehicle type
    slot_ids: list[int] = Field(default_factory=list, max_length=500)  # empty = all of the host's slots
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        return clean_code(value)

    @model_validator(mode="after")
    def _rules(self) -> "VoucherIn":
        if self.discount_type == "percent" and self.discount_value > 100:
            raise ValueError("A percentage discount can be at most 100%.")
        self.valid_from = normalize_datetime(self.valid_from)
        self.valid_until = normalize_datetime(self.valid_until)
        if self.valid_until <= self.valid_from:
            raise ValueError("The voucher must end after it starts.")
        return self

    def types_text(self) -> str:
        """Every type ticked is saved like none ticked: "" = all vehicle types."""
        chosen = {t.value for t in self.vehicle_types}
        return "" if chosen >= ALL_TYPES else ",".join(sorted(chosen))


class VoucherStatusIn(BaseModel):
    is_active: bool


_LIST_SELECT = """
    SELECT v.id, v.host_id, v.code, v.discount_type, v.discount_value, v.vehicle_types,
           v.valid_from, v.valid_until, v.is_active, v.created_at, v.updated_at,
           COUNT(b.id) AS times_used,  -- paid (confirmed) bookings only
           COALESCE(SUM(CASE WHEN b.id IS NOT NULL THEN bv.discount_amount END), 0) AS discount_given
    FROM vouchers v
    LEFT JOIN booking_vouchers bv ON bv.voucher_id = v.id
    LEFT JOIN bookings b ON b.id = bv.booking_id AND b.status = 'confirmed'
"""


def _voucher_out(row: dict, now: datetime, my_slots: list[dict] | None = None) -> dict:
    """my_slots: the host's slots (any status), for the "Where" column."""
    slot_ids = row.get("slot_ids") or []
    places = voucher_places({**row, "slot_ids": slot_ids}, my_slots) if my_slots is not None else []
    return {"id": row["id"], "code": row["code"], "discount_type": row["discount_type"],
            "slot_ids": slot_ids, "all_slots": not slot_ids, "places": places,
            "discount_value": float(row["discount_value"]),
            "label": discount_label(row["discount_type"], row["discount_value"]),
            "vehicle_types": split_types(row["vehicle_types"]),
            "valid_from": _m1().as_utc(row["valid_from"]), "valid_until": _m1().as_utc(row["valid_until"]),
            "is_active": bool(row["is_active"]), "state": voucher_state(row, now),
            "times_used": int(row.get("times_used") or 0),
            "discount_given": float(row.get("discount_given") or 0),
            "created_at": _m1().as_utc(row["created_at"])}


def _one(cursor, voucher_id: int, host_id: int) -> dict:
    cursor.execute(_LIST_SELECT + " WHERE v.id = %s AND v.host_id = %s GROUP BY v.id",
                   (voucher_id, host_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Voucher not found.")
    row = _as_dict(cursor, row)
    row["slot_ids"] = _picked_slots(cursor, [voucher_id]).get(int(voucher_id), [])
    return row


def _my_slots(cursor, host_id: int) -> list[dict]:
    """All of a host's slots (any status), for picking which ones a voucher covers."""
    cursor.execute(_HOST_SLOTS + " WHERE s.host_id = %s ORDER BY a.name, s.code", (host_id,))
    return [_as_dict(cursor, r) for r in cursor.fetchall()]


def _save_voucher_slots(cursor, voucher_id: int, host_id: int, slot_ids: list[int]) -> None:
    """Store the picked slots; every one must be this host's own slot."""
    wanted = sorted({int(s) for s in slot_ids})
    if wanted:
        mine = {int(s["id"]) for s in _my_slots(cursor, host_id)}
        if not set(wanted) <= mine:
            raise HTTPException(status_code=422, detail="Choose only your own parking slots for this voucher.")
    cursor.execute("DELETE FROM voucher_slots WHERE voucher_id = %s", (voucher_id,))
    for sid in wanted:
        cursor.execute("INSERT INTO voucher_slots (voucher_id, slot_id) VALUES (%s, %s)", (voucher_id, sid))


def _slot_out(s: dict) -> dict:
    return {"id": s["id"], "code": s["code"], "area": s["area_name"], "floor": s["floor"],
            "type": s["slot_type"], "status": s["status"],
            "address": address_label(s["area_name"], s.get("road_no"), s.get("building_name"))}


def _duplicate(exc: Exception) -> bool:
    return getattr(exc, "errno", None) == DUPLICATE_KEY


@voucher_host_router.get("")
def list_vouchers(host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(_LIST_SELECT + " WHERE v.host_id = %s GROUP BY v.id ORDER BY v.created_at DESC, v.id DESC",
                       (host["id"],))
        now = utcnow()
        rows = [_as_dict(cursor, r) for r in cursor.fetchall()]
        picked = _picked_slots(cursor, [r["id"] for r in rows])
        my_slots = _my_slots(cursor, host["id"])
        every = [_voucher_out({**r, "slot_ids": picked.get(int(r["id"]), [])}, now, my_slots) for r in rows]
        # An expired voucher can never be used again, so it is no longer listed
        # (drivers never see it either). Turned-off vouchers stay so the host can
        # turn them back on. Times used / discount given still count every voucher.
        vouchers = [v for v in every if v["state"] != "expired"]
        return {"vouchers": vouchers, "types": [t.value for t in SlotType], "currency": _m1().CURRENCY,
                "my_slots": [_slot_out(s) for s in my_slots],
                "summary": {"total": len(vouchers),
                            "active": sum(v["state"] == "active" for v in vouchers),
                            "times_used": sum(v["times_used"] for v in every),
                            "discount_given": round(sum(v["discount_given"] for v in every), 2)}}
    finally:
        cursor.close()
        db.close()


@voucher_host_router.post("", status_code=201)
def create_voucher(payload: VoucherIn, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        now = utcnow()
        try:
            cursor.execute("""INSERT INTO vouchers (host_id, code, discount_type, discount_value,
                                 vehicle_types, valid_from, valid_until, is_active, created_at, updated_at)
                              VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                           (host["id"], payload.code, payload.discount_type, payload.discount_value,
                            payload.types_text(), payload.valid_from, payload.valid_until,
                            payload.is_active, now, now))
        except Exception as exc:
            if _duplicate(exc):
                raise HTTPException(status_code=409, detail=CODE_TAKEN) from exc
            raise
        voucher_id = cursor.lastrowid
        _save_voucher_slots(cursor, voucher_id, host["id"], payload.slot_ids)
        db.commit()
        return {"voucher": _voucher_out(_one(cursor, voucher_id, host["id"]), utcnow(),
                                        _my_slots(cursor, host["id"]))}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@voucher_host_router.put("/{voucher_id}")
def edit_voucher(voucher_id: int, payload: VoucherIn, host: CurrentHost) -> dict:
    """Changes apply to future bookings; bookings that used it keep their discount."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _one(cursor, voucher_id, host["id"])
        try:
            cursor.execute("""UPDATE vouchers SET code = %s, discount_type = %s, discount_value = %s,
                                  vehicle_types = %s, valid_from = %s, valid_until = %s,
                                  is_active = %s, updated_at = %s
                              WHERE id = %s AND host_id = %s""",
                           (payload.code, payload.discount_type, payload.discount_value,
                            payload.types_text(), payload.valid_from, payload.valid_until,
                            payload.is_active, utcnow(), voucher_id, host["id"]))
        except Exception as exc:
            if _duplicate(exc):
                raise HTTPException(status_code=409, detail=CODE_TAKEN) from exc
            raise
        _save_voucher_slots(cursor, voucher_id, host["id"], payload.slot_ids)
        db.commit()
        return {"voucher": _voucher_out(_one(cursor, voucher_id, host["id"]), utcnow(),
                                        _my_slots(cursor, host["id"]))}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@voucher_host_router.patch("/{voucher_id}/status")
def set_voucher_status(voucher_id: int, payload: VoucherStatusIn, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _one(cursor, voucher_id, host["id"])
        cursor.execute("UPDATE vouchers SET is_active = %s, updated_at = %s WHERE id = %s AND host_id = %s",
                       (payload.is_active, utcnow(), voucher_id, host["id"]))
        db.commit()
        return {"voucher": _voucher_out(_one(cursor, voucher_id, host["id"]), utcnow())}
    finally:
        cursor.close()
        db.close()


@voucher_host_router.delete("/{voucher_id}", status_code=204)
def delete_voucher(voucher_id: int, host: CurrentHost) -> Response:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _one(cursor, voucher_id, host["id"])
        # Bookings keep their code and discount (copied into booking_vouchers).
        cursor.execute("UPDATE booking_vouchers SET voucher_id = NULL WHERE voucher_id = %s", (voucher_id,))
        cursor.execute("DELETE FROM vouchers WHERE id = %s AND host_id = %s", (voucher_id, host["id"]))
        db.commit()
        return Response(status_code=204)
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Driver: preview a voucher before reserving
# ---------------------------------------------------------------------------


class VoucherCheck(BaseModel):
    code: str = Field(max_length=40)
    vehicle_id: int = Field(gt=0)
    slot_id: int = Field(gt=0)
    start_at: datetime
    end_at: datetime


@voucher_driver_router.post("/check")
def check_voucher(payload: VoucherCheck, user: CurrentDriver) -> dict:
    start_at, end_at = _m1()._checked_window(payload.start_at, payload.end_at)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        vehicle = _m1()._own_vehicle(cursor, payload.vehicle_id, user["id"])
        cursor.execute("SELECT id, slot_type, vehicle_types FROM slots WHERE id = %s AND status = 'active'",
                       (payload.slot_id,))
        slot = cursor.fetchone()
        if slot is None:
            raise HTTPException(status_code=404, detail="Active parking slot not found.")
        if not slot_takes(slot, vehicle["vehicle_type"]):
            raise HTTPException(status_code=422, detail=(
                f"This is a {slot_types_text(slot)} slot, but {vehicle['plate']} is a {vehicle['vehicle_type']}."))
        # The slot is used as a slot of the vehicle's own type (see TAKES_TYPE_SQL).
        rate = _m1().require_rate(cursor, vehicle["vehicle_type"], vehicle["vehicle_type"])
        fee = _m1().fee_breakdown(vehicle["vehicle_type"], vehicle["vehicle_type"], rate, start_at, end_at)
        applied = apply_voucher(cursor, payload.code, vehicle_type=vehicle["vehicle_type"],
                                slot_id=slot["id"], amount=Decimal(str(fee["amount"])))
        return {"code": applied["code"],
                "label": discount_label(applied["discount_type"], applied["discount_value"]),
                "original_amount": float(applied["original_amount"]),
                "discount_amount": float(applied["discount_amount"]),
                "amount": float(applied["amount"]), "currency": _m1().CURRENCY}
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Driver: voucher on a booking that already exists (Member 3's booking page,
# auto-assign, or the payment screen) -- before it is paid
# ---------------------------------------------------------------------------


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)


def _my_booking(cursor, booking_id: int, user_id: int) -> dict:
    cursor.execute(_m1().VIEW_SELECT + """ JOIN booking_owners o ON o.booking_id = b.id
                   WHERE b.id = %s AND o.user_id = %s""", (booking_id, user_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Booking not found.")
    return row


def _locked_unpaid(cursor, booking_id: int, user_id: int) -> dict:
    """My booking, locked, that can still take or drop a voucher."""
    _m1().expire_unpaid_prebookings(cursor)
    cursor.execute("SELECT id FROM bookings WHERE id = %s FOR UPDATE", (booking_id,))
    cursor.fetchall()
    row = _my_booking(cursor, booking_id, user_id)
    if row["status"] == "confirmed" or row["payment_status"] == "paid":
        raise HTTPException(status_code=409, detail="This booking is already paid, so its voucher cannot change.")
    if row["status"] != "pending":
        raise HTTPException(status_code=409, detail="Only pending bookings can use a voucher.")
    if row["start_at"] <= utcnow():
        raise HTTPException(status_code=409, detail="This booking has already started.")
    return row


def _fresh(cursor, booking_id: int, user_id: int):
    return _m1()._view(cursor, _my_booking(cursor, booking_id, user_id), user_id)


@voucher_driver_router.get("/bookings/{booking_id}")
def booking_fee(booking_id: int, user: CurrentDriver):
    """The booking with its fee (after any voucher), as Member 1's pre-booking returns it."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _m1().expire_unpaid_prebookings(cursor)
        db.commit()
        return _fresh(cursor, booking_id, user["id"])
    finally:
        cursor.close()
        db.close()


@voucher_driver_router.post("/bookings/{booking_id}")
def apply_to_booking(booking_id: int, payload: CodeIn, user: CurrentDriver):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        row = _locked_unpaid(cursor, booking_id, user["id"])
        stored = row["has_details"] is not None
        # A new code replaces the old one, so work from the fee before any voucher.
        cursor.execute("DELETE FROM booking_vouchers WHERE booking_id = %s", (booking_id,))
        if stored:
            vehicle_type = row["d_vehicle_type"]
            original = Decimal(row["voucher_original"] if row["voucher_code"] else row["amount"])
        else:
            fee = _m1()._legacy_fee(cursor, row, user["id"])
            if fee is None:
                raise HTTPException(status_code=409, detail=(
                    "This booking has no fee yet: register this vehicle under My vehicles "
                    "(and the host must set a rate) first."))
            vehicle_type, original = fee["vehicle_type"], Decimal(str(fee["amount"]))
        applied = apply_voucher(cursor, payload.code, vehicle_type=vehicle_type,
                                slot_id=row["slot_id"], amount=original)
        record_booking_voucher(cursor, booking_id, applied)
        if stored:
            cursor.execute("UPDATE prebooking_details SET amount = %s WHERE booking_id = %s",
                           (applied["amount"], booking_id))
        if applied["amount"] == 0:  # the voucher covers the whole fee: nothing to pay
            if not stored:
                cursor.execute("""SELECT id FROM vehicles WHERE plate_key = %s AND user_id = %s
                                  AND approval_status = 'approved'""",
                               (_m1().plate_key(row["vehicle_plate"]), user["id"]))
                vehicle = cursor.fetchone()
                cursor.execute("""INSERT INTO prebooking_details (booking_id, vehicle_id, vehicle_type,
                                     slot_type, hourly_rate, billed_hours, amount, created_at)
                                  VALUES (%s, %s, %s, %s, %s, %s, 0, %s)""",
                               (booking_id, vehicle["id"] if vehicle else None, fee["vehicle_type"],
                                fee["slot_type"], fee["hourly_rate"], fee["billed_hours"], utcnow()))
            _m1().mark_booking_paid(cursor, booking_id, "Voucher", f"VOUCHER-{applied['code']}")
        db.commit()
        return _fresh(cursor, booking_id, user["id"])
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@voucher_driver_router.delete("/bookings/{booking_id}")
def remove_from_booking(booking_id: int, user: CurrentDriver):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        row = _locked_unpaid(cursor, booking_id, user["id"])
        if not row["voucher_code"]:
            raise HTTPException(status_code=404, detail="This booking has no voucher.")
        if row["has_details"] is not None:
            cursor.execute("UPDATE prebooking_details SET amount = %s WHERE booking_id = %s",
                           (row["voucher_original"], booking_id))
        cursor.execute("DELETE FROM booking_vouchers WHERE booking_id = %s", (booking_id,))
        db.commit()
        return _fresh(cursor, booking_id, user["id"])
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()

@voucher_driver_router.get("/available")
def available_vouchers(user: CurrentDriver,
                       area: str | None = Query(None, max_length=100),
                       slot_id: int | None = Query(None, gt=0),
                       vehicle_type: SlotType | None = None) -> dict:
    """Vouchers a driver can use right now, each with the exact places it works
    at (slot ID, area, road, house/building, floor). Only hosts who offer a
    voucher are listed, and only at the slots that voucher covers.

    area          only vouchers usable in this parking area (name, any case)
    slot_id       only vouchers usable at this slot
    vehicle_type  only vouchers (and places) for this vehicle type
    `areas` lists every area that has a voucher, for the filter.
    """
    now = utcnow()
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        vouchers = _live_vouchers(cursor, now)
        slots = _active_slots_of(cursor, [v["host_id"] for v in vouchers])
        wanted_area = normalize_place(area) if area else None
        names = _host_names(cursor, [v["host_id"] for v in vouchers])
        out, all_areas = [], set()
        for v in vouchers:
            types = split_types(v["vehicle_types"])
            if vehicle_type is not None and types and vehicle_type.value not in types:
                continue
            places = voucher_places(v, slots)
            if vehicle_type is not None:
                places = [pl for pl in places if vehicle_type.value in pl["types"]]
            all_areas.update(pl["area"] for pl in places)
            if wanted_area:
                places = [pl for pl in places if normalize_place(pl["area"]) == wanted_area]
            if slot_id is not None:
                places = [pl for pl in places if pl["slot_id"] == slot_id]
            if not places:
                continue  # nowhere to use it (with these filters)
            out.append({
                "code": v["code"],
                "host_name": names.get(int(v["host_id"]), "Host"),
                "label": discount_label(v["discount_type"], v["discount_value"]),
                "discount_type": v["discount_type"], "discount_value": float(v["discount_value"]),
                "vehicle_types": types,
                "valid_from": _m1().as_utc(v["valid_from"]), "valid_until": _m1().as_utc(v["valid_until"]),
                "all_slots": not v["slot_ids"],
                "areas": sorted({pl["area"] for pl in places}, key=str.lower),
                "places": places,
            })
        return {"now": _m1().as_utc(now), "areas": sorted(all_areas, key=str.lower), "vouchers": out}
    finally:
        cursor.close()
        db.close()

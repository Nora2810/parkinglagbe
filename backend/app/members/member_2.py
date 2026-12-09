"""Humaira Fairuj (23201567): Module 1 F2 and Module 2 F2.

Module 1 F2 - Parking Slot Administration & Type Restrictions (host panel)
    GET    /api/v1/host/slots              list + filters + summary + options
    GET    /api/v1/host/slots/dashboard    overview for the host Dashboard page
    POST   /api/v1/host/slots              create (slot ID is auto-generated)
    GET    /api/v1/host/slots/{id}         one slot
    PUT    /api/v1/host/slots/{id}         edit (slot ID never changes)
    PATCH  /api/v1/host/slots/{id}/status  active <-> maintenance
    DELETE /api/v1/host/slots/{id}         delete (blocked if it has history)

    A slot in maintenance is excluded from booking and availability counts
    (member_3's dashboard and lock_bookable_slot only use status='active').

Module 2 F2 - Auto-Assignment of Nearest Slot (driver)
    GET    /api/v1/auto-assign/areas       known places (typing suggestions)
    POST   /api/v1/auto-assign/preview     which slot would be assigned
    POST   /api/v1/auto-assign/book        book the assigned slot, or one the driver
                                           picked from the list (slot_id)

    The driver types a preferred location ("Dhanmondi", "dhan", "Gulshan 2").
    It is matched against parking area names and addresses (match_areas).
    Candidates are active slots whose type matches the vehicle type and that
    are free for the whole requested window. They are ranked by: inside the
    matched location first, then distance from that location (or from the
    driver, if coordinates are sent; the map/GPS option is off in the UI for
    now), then floor level, then slot ID. When the location has no free slot
    the nearest slot in an area around it (within NEARBY_KM) is used; areas
    further away are never offered.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.database import assign_booking_owner, get_db, utcnow
from backend.app.members.common_auth import CurrentDriver, require_roles
from backend.app.members.member_3 import (
    SlotStatus,
    SlotType,
    _floor_sort_key,
    find_booking_conflict,
    lock_bookable_slot,
    normalize_datetime,
    validate_booking_window,
)

CurrentHost = Annotated[dict, Depends(require_roles("host"))]

host_router = APIRouter(prefix="/api/v1/host/slots", tags=["host slots"])
assign_router = APIRouter(prefix="/api/v1/auto-assign", tags=["auto-assign"])

FLOOR_RE = re.compile(r"^[A-Za-z0-9-]{1,10}$")
DUPLICATE_KEY = 1062
NEARBY_KM = 3.0  # "around" the typed place: fallback slots must be this close

# Built-in list of Dhaka areas with the approximate centre point of each
# (latitude, longitude), read off a map. When a host types one of these as a
# slot's area, the area gets these coordinates automatically, so distances can
# be calculated without the host entering any numbers. Areas not in the list
# are still saved; they just have no coordinates until the map pin arrives.
DHAKA_PLACES: dict[str, tuple[float, float]] = {
    "Agargaon": (23.7780, 90.3780),
    "Azimpur": (23.7270, 90.3860),
    "Badda": (23.7800, 90.4260),
    "Banani": (23.7937, 90.4043),
    "Banglamotor": (23.7460, 90.3940),
    "Baridhara": (23.8000, 90.4210),
    "Bashabo": (23.7400, 90.4300),
    "Bashundhara": (23.8190, 90.4520),
    "Dhanmondi": (23.7461, 90.3742),
    "Elephant Road": (23.7390, 90.3880),
    "Farmgate": (23.7577, 90.3897),
    "Gabtoli": (23.7830, 90.3440),
    "Gulshan": (23.7925, 90.4078),
    "Gulshan 1": (23.7806, 90.4163),
    "Gulshan 2": (23.7949, 90.4143),
    "Hazaribagh": (23.7350, 90.3700),
    "Jatrabari": (23.7100, 90.4350),
    "Kalabagan": (23.7495, 90.3835),
    "Karwan Bazar": (23.7507, 90.3933),
    "Khilgaon": (23.7510, 90.4290),
    "Khilkhet": (23.8290, 90.4220),
    "Lalmatia": (23.7560, 90.3685),
    "Malibagh": (23.7480, 90.4180),
    "Mirpur": (23.8223, 90.3654),
    "Mirpur 10": (23.8069, 90.3687),
    "Moghbazar": (23.7490, 90.4060),
    "Mohakhali": (23.7780, 90.4000),
    "Mohammadpur": (23.7640, 90.3590),
    "Motijheel": (23.7330, 90.4172),
    "New Market": (23.7333, 90.3850),
    "Old Dhaka": (23.7100, 90.4070),
    "Paltan": (23.7365, 90.4130),
    "Panthapath": (23.7516, 90.3870),
    "Rampura": (23.7610, 90.4210),
    "Shahbagh": (23.7389, 90.3958),
    "Shantinagar": (23.7390, 90.4150),
    "Shyamoli": (23.7740, 90.3650),
    "Tejgaon": (23.7639, 90.3925),
    "Uttara": (23.8759, 90.3795),
    "Wari": (23.7180, 90.4190),
}
# Other spellings people commonly type -> the name used in DHAKA_PLACES.
DHAKA_ALIASES: dict[str, str] = {
    "dhanmondi 27": "Dhanmondi", "kawran bazar": "Karwan Bazar", "kawran bazaar": "Karwan Bazar",
    "karwan bazaar": "Karwan Bazar", "mohammedpur": "Mohammadpur", "mogbazar": "Moghbazar",
    "maghbazar": "Moghbazar", "puran dhaka": "Old Dhaka", "sadarghat": "Old Dhaka",
    "bashundhara r a": "Bashundhara", "motijhil": "Motijheel", "shahbag": "Shahbagh",
}


# ---------------------------------------------------------------------------
# Schema additions (idempotent; slots gets the address fields from the design)
# ---------------------------------------------------------------------------


def ensure_member_2_schema() -> None:
    """Add slots.road_no / building_name / host_id / hourly_rate if they do not exist yet."""
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name = 'slots'
        """)
        existing = {str(row[0]).lower() for row in cursor.fetchall()}
        if "road_no" not in existing:
            cursor.execute("ALTER TABLE slots ADD COLUMN road_no VARCHAR(30) NULL")
        if "building_name" not in existing:
            cursor.execute("ALTER TABLE slots ADD COLUMN building_name VARCHAR(120) NULL")
        if "host_id" not in existing:  # the host who added the slot (shown on their profile)
            cursor.execute("ALTER TABLE slots ADD COLUMN host_id INT NULL")
            cursor.execute("CREATE INDEX ix_slots_host ON slots (host_id)")
        if "hourly_rate" not in existing:  # what a driver pays per hour for this slot (BDT)
            cursor.execute("ALTER TABLE slots ADD COLUMN hourly_rate DECIMAL(10,2) NULL")
        # Areas saved without coordinates get them from the Dhaka list if known.
        cursor.execute("SELECT id, name FROM parking_areas WHERE latitude IS NULL OR longitude IS NULL")
        for area_id, name in cursor.fetchall():
            place = known_place(str(name))
            if place:
                cursor.execute("UPDATE parking_areas SET latitude = %s, longitude = %s WHERE id = %s",
                               (place[1], place[2], area_id))
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Pure helpers (unit tested in backend/tests/test_member_2.py)
# ---------------------------------------------------------------------------


def clean_text(value: Any) -> Any:
    """Collapse whitespace; empty strings become None."""
    if isinstance(value, str):
        value = " ".join(value.split())
        return value or None
    return value


def slot_code_letter(area_name: str) -> str:
    """First ASCII letter of the area name (Dhanmondi -> D), or S."""
    return next((c for c in area_name.upper() if c.isascii() and c.isalpha()), "S")


def next_slot_code(area_name: str, existing_codes: list[str]) -> str:
    """Auto slot ID: first letter of the area + running number from 101 (D-101)."""
    letter = slot_code_letter(area_name)
    pattern = re.compile(rf"^{letter}-(\d+)$")
    numbers = [int(m.group(1)) for code in existing_codes if (m := pattern.match(code))]
    return f"{letter}-{max(numbers, default=100) + 1}"


def address_label(area: str, road_no: str | None, building: str | None) -> str:
    parts = [area]
    if road_no:
        parts.append(f"Road {road_no}")
    if building:
        parts.append(building)
    return " · ".join(parts)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in kilometres."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def floor_level(floor: str) -> int:
    """How many levels a floor is from the ground: G/0 -> 0, 2 -> 2, B2 -> 2."""
    value = (floor or "").strip().upper()
    if value in ("G", "GF", "GROUND", "0", ""):
        return 0
    if value.isdigit():
        return int(value)
    match = re.fullmatch(r"(?:B|LG|UG|L)-?(\d+)", value)
    if match:
        return int(match.group(1))
    digits = re.findall(r"\d+", value)
    return int(digits[0]) if digits else 99


def normalize_place(text: str) -> str:
    """Lower-case and collapse whitespace/punctuation: ' Dhanmondi,  Road 27 ' -> 'dhanmondi road 27'."""
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower()).split())



def match_areas(query: str, areas: list[dict]) -> list[dict]:
    """Areas whose name or address matches the typed location.

    1. The whole query appears in the name or address ("dhan" -> Dhanmondi).
    2. Otherwise any word of 3+ letters from the query appears in the name or
       address ("parking near gulshan" -> Gulshan).
    Each area needs: id, name, address.
    """
    q = normalize_place(query)
    if not q:
        return []

    def haystack(area: dict) -> str:
        return normalize_place(f"{area.get('name') or ''} {area.get('address') or ''}")

    exact = [a for a in areas if q in haystack(a)]
    if exact:
        return exact
    words = [w for w in q.split() if len(w) >= 3]
    return [a for a in areas if any(w in haystack(a) for w in words)]


def rank_candidates(candidates: list[dict], preferred_area_ids: set[int] | int,
                    origin: tuple[float, float] | None) -> list[dict]:
    """Order free slots nearest-first and annotate each with distance_km.

    Each candidate needs: id, code, area_id, floor, latitude, longitude.
    preferred_area_ids are the areas matching the driver's location.
    origin is the driver's (lat, lng), or the centre of the matched areas.
    """
    if isinstance(preferred_area_ids, int):
        preferred_area_ids = {preferred_area_ids}
    preferred = {int(i) for i in preferred_area_ids}
    ranked = []
    for slot in candidates:
        distance = None
        if origin and slot.get("latitude") is not None and slot.get("longitude") is not None:
            distance = haversine_km(origin[0], origin[1],
                                    float(slot["latitude"]), float(slot["longitude"]))
        ranked.append({**slot, "distance_km": None if distance is None else round(distance, 2),
                       "floor_level": floor_level(slot["floor"]),
                       "in_location": int(slot["area_id"]) in preferred})
    ranked.sort(key=lambda s: (
        not s["in_location"],
        s["distance_km"] is None,
        s["distance_km"] if s["distance_km"] is not None else 0.0,
        s["floor_level"],
        s["code"],
    ))
    return ranked


def within_reach(ranked: list[dict], radius_km: float = NEARBY_KM) -> list[dict]:
    """Keep slots in the typed place plus those within radius_km around it."""
    return [s for s in ranked if s["in_location"]
            or (s["distance_km"] is not None and s["distance_km"] <= radius_km)]


# ---------------------------------------------------------------------------
# Module 1 F2: host slot administration
# ---------------------------------------------------------------------------


class SlotIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    area: str = Field(min_length=1, max_length=120)
    floor: str = Field(min_length=1, max_length=10)
    slot_type: SlotType = Field(alias="type")
    status: SlotStatus = SlotStatus.ACTIVE
    road_no: str | None = Field(default=None, max_length=30)
    building_name: str | None = Field(default=None, max_length=120)
    # Rate per hour in BDT. The host panel always sends it; None keeps older callers working.
    hourly_rate: Decimal | None = Field(default=None, gt=0, le=100000, max_digits=8, decimal_places=2)

    @field_validator("area", "floor", "road_no", "building_name", mode="before")
    @classmethod
    def _strip(cls, value: Any) -> Any:
        return clean_text(value)

    @field_validator("floor")
    @classmethod
    def _floor(cls, value: str) -> str:
        if not FLOOR_RE.match(value):
            raise ValueError("Floor may only contain letters, digits and '-' (e.g. G, 2, B2).")
        return value.upper()


class StatusIn(BaseModel):
    status: SlotStatus


class SlotOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: int
    code: str
    area_id: int
    area: str
    floor: str
    slot_type: SlotType = Field(alias="type")
    type_code: str
    status: SlotStatus
    road_no: str | None
    building_name: str | None
    hourly_rate: float | None = None
    address_label: str
    upcoming_bookings: int = 0
    created_at: datetime
    updated_at: datetime


class SlotSummary(BaseModel):
    total: int
    active: int
    maintenance: int


class AreaOption(BaseModel):
    id: int
    name: str
    latitude: float | None = None
    longitude: float | None = None


class PlaceLookup(BaseModel):
    """Where an area typed by the host is on the map (for the slot preview)."""
    area: str
    name: str | None            # area name as it will be saved / matched
    latitude: float | None
    longitude: float | None
    source: str                 # "saved" (existing area), "dhaka_list" or "unknown"


class SlotOptions(BaseModel):
    known_places: list[str] = []
    areas: list[AreaOption]
    floors: list[str]
    types: list[SlotType]


class SlotListResponse(BaseModel):
    summary: SlotSummary
    items: list[SlotOut]
    options: SlotOptions


SLOT_SELECT = """
    SELECT s.id, s.code, s.area_id, a.name AS area, s.floor, s.slot_type, s.status,
           s.road_no, s.building_name, s.hourly_rate, s.created_at, s.updated_at
    FROM slots s JOIN parking_areas a ON a.id = s.area_id
"""


def _upcoming_counts(cursor, slot_ids: list[int] | None = None) -> dict[int, int]:
    """Pending/confirmed bookings that have not ended yet, per slot."""
    sql = """
        SELECT slot_id, COUNT(*) AS n FROM bookings
        WHERE status IN ('pending', 'confirmed') AND end_at > %s
    """
    params: list[object] = [utcnow()]
    if slot_ids:
        sql += f" AND slot_id IN ({', '.join(['%s'] * len(slot_ids))})"
        params.extend(slot_ids)
    cursor.execute(sql + " GROUP BY slot_id", tuple(params))
    return {int(row["slot_id"]): int(row["n"]) for row in cursor.fetchall()}


def _to_out(row: dict, upcoming: int = 0) -> SlotOut:
    slot_type = SlotType(row["slot_type"])
    return SlotOut(
        id=row["id"], code=row["code"], area_id=row["area_id"], area=row["area"],
        floor=row["floor"], type=slot_type, type_code=slot_type.short_code,
        status=SlotStatus(row["status"]), road_no=row.get("road_no"),
        building_name=row.get("building_name"),
        hourly_rate=float(row["hourly_rate"]) if row.get("hourly_rate") is not None else None,
        address_label=address_label(row["area"], row.get("road_no"), row.get("building_name")),
        upcoming_bookings=upcoming, created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _load(cursor, slot_id: int) -> dict:
    cursor.execute(SLOT_SELECT + " WHERE s.id = %s", (slot_id,))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Slot not found.")
    return row


def _load_out(cursor, slot_id: int) -> SlotOut:
    row = _load(cursor, slot_id)
    return _to_out(row, _upcoming_counts(cursor, [slot_id]).get(slot_id, 0))


def known_place(name: str) -> tuple[str, float, float] | None:
    """Look a typed area up in the built-in Dhaka list.

    Returns (list name, latitude, longitude) or None. Tries, in order:
    the exact name ("banani" -> Banani), a known other spelling
    ("kawran bazar" -> Karwan Bazar), then the longest list name that appears
    as whole words in the text ("Banani Road 11" -> Banani,
    "Gulshan 2 Circle" -> Gulshan 2).
    """
    text = normalize_place(name)
    if not text:
        return None
    by_key = {normalize_place(k): k for k in DHAKA_PLACES}
    by_key.update({normalize_place(a): k for a, k in DHAKA_ALIASES.items()})
    if text in by_key:
        key = by_key[text]
    else:
        padded = f" {text} "
        hits = [k for k in by_key if f" {k} " in padded]
        if not hits:
            return None
        key = by_key[max(hits, key=len)]
    lat, lng = DHAKA_PLACES[key]
    return key, lat, lng

def _get_or_create_area(cursor, name: str) -> dict:
    """Reuse an area with the same name (any case) or create it.

    Coordinates come from the built-in Dhaka list when the name is known, so
    a new area like "Banani" can be used for distance straight away.
    """
    cursor.execute("""SELECT id, name, latitude, longitude FROM parking_areas
                      WHERE LOWER(name) = LOWER(%s)""", (name,))
    area = cursor.fetchone()
    place = known_place(name)
    if area is None:
        lat, lng = (place[1], place[2]) if place else (None, None)
        cursor.execute("""
            INSERT INTO parking_areas (name, latitude, longitude, is_active, created_at)
            VALUES (%s, %s, %s, TRUE, %s)
        """, (name, lat, lng, utcnow()))
        area = {"id": cursor.lastrowid, "name": name, "latitude": lat, "longitude": lng}
    elif (area["latitude"] is None or area["longitude"] is None) and place:
        cursor.execute("UPDATE parking_areas SET latitude = %s, longitude = %s WHERE id = %s",
                       (place[1], place[2], area["id"]))
    return area


@host_router.get("", response_model=SlotListResponse, response_model_by_alias=True)
def list_slots(
    host: CurrentHost,
    q: str | None = Query(None, max_length=60, description="Search slot ID"),
    area_id: int | None = Query(None, ge=1),
    floor: str | None = Query(None, max_length=10),
    slot_type: SlotType | None = Query(None, alias="type"),
    status: SlotStatus | None = None,
):
    where: list[str] = []
    params: list[object] = []
    if q and q.strip():
        where.append("LOWER(s.code) LIKE %s")
        params.append(f"%{q.strip().lower()}%")
    if area_id:
        where.append("s.area_id = %s")
        params.append(area_id)
    if floor:
        where.append("LOWER(s.floor) = LOWER(%s)")
        params.append(floor)
    if slot_type:
        where.append("s.slot_type = %s")
        params.append(slot_type.value)
    if status:
        where.append("s.status = %s")
        params.append(status.value)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        sql = SLOT_SELECT + (f" WHERE {' AND '.join(where)}" if where else "")
        cursor.execute(sql + " ORDER BY a.name, s.floor, s.code", tuple(params))
        rows = list(cursor.fetchall())
        upcoming = _upcoming_counts(cursor)

        cursor.execute("SELECT status, COUNT(*) AS n FROM slots GROUP BY status")
        by_status = {row["status"]: int(row["n"]) for row in cursor.fetchall()}
        cursor.execute("SELECT DISTINCT floor FROM slots")
        floors = [row["floor"] for row in cursor.fetchall()]
        cursor.execute("SELECT id, name, latitude, longitude FROM parking_areas ORDER BY name")
        areas = [AreaOption(**row) for row in cursor.fetchall()]
    finally:
        cursor.close()
        db.close()

    maintenance = by_status.get(SlotStatus.MAINTENANCE.value, 0)
    total = sum(by_status.values())
    return SlotListResponse(
        summary=SlotSummary(total=total, active=total - maintenance, maintenance=maintenance),
        items=[_to_out(row, upcoming.get(int(row["id"]), 0)) for row in rows],
        options=SlotOptions(known_places=sorted(DHAKA_PLACES), areas=areas, floors=sorted(floors, key=_floor_sort_key),
                            types=list(SlotType)),
    )


# Declared before "/{slot_id}" so "dashboard" is not read as a slot id.
@host_router.get("/dashboard")
def host_dashboard(host: CurrentHost) -> dict:
    """Overview for the host panel: slot counts, who is parked now, bookings per
    area and the next bookings. Covers the same slots as the Parking Slots list."""
    now = utcnow()
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT status, COUNT(*) AS n FROM slots GROUP BY status")
        by_status = {row["status"]: int(row["n"]) for row in cursor.fetchall()}
        cursor.execute("SELECT COUNT(DISTINCT slot_id) AS n FROM parking_sessions WHERE exit_at IS NULL")
        occupied = int(cursor.fetchone()["n"] or 0)
        cursor.execute("""SELECT status, COUNT(*) AS n FROM bookings
                          WHERE status IN ('pending', 'confirmed') AND end_at > %s
                          GROUP BY status""", (now,))
        upcoming_by_status = {row["status"]: int(row["n"]) for row in cursor.fetchall()}
        cursor.execute("""
            SELECT a.name AS area, COUNT(*) AS slots,
                   SUM(s.status = 'active') AS active,
                   SUM(s.status = 'maintenance') AS maintenance,
                   COALESCE(SUM(u.n), 0) AS upcoming
            FROM slots s JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN (SELECT slot_id, COUNT(*) AS n FROM bookings
                       WHERE status IN ('pending', 'confirmed') AND end_at > %s
                       GROUP BY slot_id) u ON u.slot_id = s.id
            GROUP BY a.name ORDER BY a.name""", (now,))
        areas = [{"area": row["area"], "slots": int(row["slots"]), "active": int(row["active"] or 0),
                  "maintenance": int(row["maintenance"] or 0), "upcoming_bookings": int(row["upcoming"] or 0)}
                 for row in cursor.fetchall()]
        cursor.execute("""
            SELECT b.id, s.code AS slot_code, a.name AS area, s.slot_type, b.vehicle_plate,
                   b.start_at, b.end_at, b.status, u.full_name AS driver_name
            FROM bookings b JOIN slots s ON s.id = b.slot_id
            JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN booking_owners o ON o.booking_id = b.id
            LEFT JOIN users u ON u.id = o.user_id
            WHERE b.status IN ('pending', 'confirmed') AND b.end_at > %s
            ORDER BY b.start_at LIMIT 10""", (now,))
        next_bookings = list(cursor.fetchall())
    finally:
        cursor.close()
        db.close()

    maintenance = by_status.get(SlotStatus.MAINTENANCE.value, 0)
    total = sum(by_status.values())
    return {
        "summary": {
            "total": total, "active": total - maintenance, "maintenance": maintenance,
            "occupied_now": occupied,
            "upcoming_bookings": sum(upcoming_by_status.values()),
            "pending_bookings": upcoming_by_status.get("pending", 0),
        },
        "areas": areas,
        "next_bookings": next_bookings,
    }


# Declared before "/{slot_id}" so "place-lookup" is not read as a slot id.
@host_router.get("/place-lookup", response_model=PlaceLookup)
def place_lookup(host: CurrentHost, area: str = Query(..., min_length=1, max_length=120)):
    """Coordinates the area would get: saved area first, then the Dhaka list."""
    typed = " ".join(area.split())
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT name, latitude, longitude FROM parking_areas
                          WHERE LOWER(name) = LOWER(%s)""", (typed,))
        row = cursor.fetchone()
    finally:
        cursor.close()
        db.close()
    if row and row["latitude"] is not None and row["longitude"] is not None:
        return PlaceLookup(area=typed, name=row["name"], latitude=row["latitude"],
                           longitude=row["longitude"], source="saved")
    place = known_place(typed)
    if place:
        return PlaceLookup(area=typed, name=row["name"] if row else typed,
                           latitude=place[1], longitude=place[2], source="dhaka_list")
    return PlaceLookup(area=typed, name=row["name"] if row else typed,
                       latitude=None, longitude=None, source="unknown")


@host_router.get("/{slot_id}", response_model=SlotOut, response_model_by_alias=True)
def get_slot(slot_id: int, host: CurrentHost):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        return _load_out(cursor, slot_id)
    finally:
        cursor.close()
        db.close()


@host_router.post("", response_model=SlotOut, status_code=201, response_model_by_alias=True)
def create_slot(payload: SlotIn, host: CurrentHost):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        for _ in range(3):  # retry if two hosts grab the same auto ID at once
            try:
                area = _get_or_create_area(cursor, payload.area)
                letter = slot_code_letter(area["name"])
                cursor.execute("SELECT code FROM slots WHERE code LIKE %s", (f"{letter}-%",))
                code = next_slot_code(area["name"], [row["code"] for row in cursor.fetchall()])
                now = utcnow()
                cursor.execute("""
                    INSERT INTO slots (code, area_id, floor, slot_type, status, road_no,
                                       building_name, hourly_rate, host_id, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (code, area["id"], payload.floor, payload.slot_type.value,
                      payload.status.value, payload.road_no, payload.building_name,
                      payload.hourly_rate, host["id"], now, now))
                slot_id = cursor.lastrowid
                db.commit()
                break
            except Exception as exc:
                db.rollback()
                if getattr(exc, "errno", None) != DUPLICATE_KEY:
                    raise
        else:
            raise HTTPException(status_code=409, detail="Could not generate a unique slot ID, try again.")
        return _load_out(cursor, slot_id)
    finally:
        cursor.close()
        db.close()


@host_router.put("/{slot_id}", response_model=SlotOut, response_model_by_alias=True)
def update_slot(slot_id: int, payload: SlotIn, host: CurrentHost):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _load(cursor, slot_id)  # the slot code is intentionally left untouched
        area = _get_or_create_area(cursor, payload.area)
        cursor.execute("""
            UPDATE slots SET area_id = %s, floor = %s, slot_type = %s, status = %s,
                             road_no = %s, building_name = %s, hourly_rate = %s, updated_at = %s
            WHERE id = %s
        """, (area["id"], payload.floor, payload.slot_type.value, payload.status.value,
              payload.road_no, payload.building_name, payload.hourly_rate, utcnow(), slot_id))
        db.commit()
        return _load_out(cursor, slot_id)
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@host_router.patch("/{slot_id}/status", response_model=SlotOut, response_model_by_alias=True)
def set_status(slot_id: int, payload: StatusIn, host: CurrentHost):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _load(cursor, slot_id)
        cursor.execute("UPDATE slots SET status = %s, updated_at = %s WHERE id = %s",
                       (payload.status.value, utcnow(), slot_id))
        db.commit()
        return _load_out(cursor, slot_id)
    finally:
        cursor.close()
        db.close()


@host_router.delete("/{slot_id}", status_code=204)
def delete_slot(slot_id: int, host: CurrentHost) -> Response:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _load(cursor, slot_id)
        cursor.execute("""
            SELECT EXISTS(SELECT 1 FROM bookings WHERE slot_id = %s)
                OR EXISTS(SELECT 1 FROM parking_sessions WHERE slot_id = %s) AS used
        """, (slot_id, slot_id))
        if cursor.fetchone()["used"]:
            raise HTTPException(status_code=409, detail=(
                "This slot has booking or parking history and cannot be deleted. "
                "Put it in maintenance mode instead."
            ))
        cursor.execute("DELETE FROM slots WHERE id = %s", (slot_id,))
        db.commit()
        return Response(status_code=204)
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Module 2 F2: auto-assignment of the nearest slot
# ---------------------------------------------------------------------------


class AssignRequest(BaseModel):
    location: str = Field(min_length=2, max_length=100,
                          description="Preferred place, e.g. Dhanmondi")
    vehicle_type: SlotType
    start_at: datetime
    end_at: datetime
    # Optional driver position. The map / current-location option is turned
    # off in the UI for now, so normally the location text is all we get.
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("location")
    @classmethod
    def _clean_location(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(normalize_place(value)) < 2:
            raise ValueError("Enter a place name, e.g. Dhanmondi.")
        return value


class AssignBookRequest(AssignRequest):
    # One of the driver's own vehicles that the system admin has approved.
    vehicle_id: int = Field(gt=0)
    # The nearest slot is suggested, but the driver may pick any slot from the
    # preview list (in the place or around it). None = take the nearest.
    slot_id: int | None = Field(default=None, gt=0)


class AssignedSlot(BaseModel):
    id: int
    code: str
    area_id: int
    area_name: str
    address: str | None
    floor: str
    type: SlotType
    distance_km: float | None
    in_location: bool


class AssignPreview(BaseModel):
    location: str
    matched_areas: list[str]
    slot: AssignedSlot
    fallback: bool
    message: str
    radius_km: float
    available: list[AssignedSlot]      # every free matching slot in the location
    nearby: list[AssignedSlot]         # free matching slots in areas around it


class AssignBooking(BaseModel):
    id: int
    user_id: int
    location: str
    matched_areas: list[str]
    slot: AssignedSlot
    fallback: bool
    message: str
    vehicle_plate: str
    start_at: datetime
    end_at: datetime
    status: str


class AreaChoice(BaseModel):
    id: int
    name: str
    address: str | None
    latitude: float | None
    longitude: float | None
    active_slots: dict[str, int]


def _free_candidates(cursor, vehicle_type: SlotType, start_at: datetime,
                     end_at: datetime) -> list[dict]:
    """Active slots of this type with no booking or stay overlapping the window."""
    cursor.execute("""
        SELECT s.id, s.code, s.area_id, s.floor, s.slot_type, s.road_no, s.building_name,
               a.name AS area_name, a.address, a.latitude, a.longitude
        FROM slots s JOIN parking_areas a ON a.id = s.area_id
        WHERE s.slot_type = %s AND s.status = 'active' AND a.is_active = 1
          AND NOT EXISTS (
              SELECT 1 FROM bookings b
              WHERE b.slot_id = s.id AND b.status IN ('pending', 'confirmed')
                AND b.start_at < %s AND b.end_at > %s
          )
          AND NOT EXISTS (
              SELECT 1 FROM parking_sessions p
              WHERE p.slot_id = s.id AND p.entry_at < %s
                AND (p.exit_at IS NULL OR p.exit_at > %s)
          )
    """, (vehicle_type.value, end_at, start_at, end_at, start_at))
    return list(cursor.fetchall())


def _validated_window(payload: AssignRequest) -> tuple[datetime, datetime]:
    start_at = normalize_datetime(payload.start_at)
    end_at = normalize_datetime(payload.end_at)
    validate_booking_window(start_at, end_at)
    return start_at, end_at


def _matched_location(cursor, payload: AssignRequest) -> list[dict]:
    cursor.execute("""SELECT id, name, address, latitude, longitude
                      FROM parking_areas WHERE is_active = 1 ORDER BY name""")
    matched = match_areas(payload.location, list(cursor.fetchall()))
    if not matched:
        raise HTTPException(status_code=404, detail=(
            f'No parking area matches "{payload.location}". '
            "Try an area name such as Dhanmondi or Gulshan."
        ))
    return matched


def _ranked_for(cursor, payload: AssignRequest, start_at: datetime,
                end_at: datetime) -> tuple[list[dict], list[dict]]:
    """(matched areas, free slots ranked nearest-first from the location)."""
    matched = _matched_location(cursor, payload)
    if payload.latitude is not None and payload.longitude is not None:
        origin = (payload.latitude, payload.longitude)
    else:
        # Centre of the matched areas that have coordinates.
        points = [(float(a["latitude"]), float(a["longitude"])) for a in matched
                  if a["latitude"] is not None and a["longitude"] is not None]
        origin = (sum(p[0] for p in points) / len(points),
                  sum(p[1] for p in points) / len(points)) if points else None
    candidates = _free_candidates(cursor, payload.vehicle_type, start_at, end_at)
    ranked = rank_candidates(candidates, {a["id"] for a in matched}, origin)
    return matched, within_reach(ranked)


def _assigned(slot: dict) -> AssignedSlot:
    if slot.get("road_no") or slot.get("building_name"):
        address = address_label(slot["area_name"], slot.get("road_no"), slot.get("building_name"))
    else:
        address = slot.get("address")
    return AssignedSlot(
        id=slot["id"], code=slot["code"], area_id=slot["area_id"], area_name=slot["area_name"],
        address=address, floor=slot["floor"], type=SlotType(slot["slot_type"]),
        distance_km=slot.get("distance_km"), in_location=bool(slot.get("in_location")),
    )


def _place_label(matched: list[dict]) -> str:
    names = [a["name"] for a in matched]
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _message(matched: list[dict], slot: dict, vehicle_type: SlotType) -> tuple[bool, str]:
    if slot.get("in_location"):
        return False, (f"Nearest free {vehicle_type.value} slot in {slot['area_name']}: "
                       f"{slot['code']} (floor {slot['floor']}).")
    away = f", {slot['distance_km']} km away" if slot.get("distance_km") is not None else ""
    return True, (f"{_place_label(matched)} has no free {vehicle_type.value} slot for that time. "
                  f"Assigned the nearest slot around it: {slot['code']} in {slot['area_name']}{away}.")


def _no_slot_error(payload: AssignRequest, matched: list[dict]) -> HTTPException:
    return HTTPException(status_code=409, detail=(
        f"No free {payload.vehicle_type.value} slot in or around {_place_label(matched)} "
        f"(within {NEARBY_KM:g} km) for that time. Try a different time or place."
    ))


@assign_router.get("/areas", response_model=list[AreaChoice])
def assign_areas(user: CurrentDriver):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT a.id, a.name, a.address, a.latitude, a.longitude, s.slot_type,
                   COUNT(s.id) AS n
            FROM parking_areas a
            LEFT JOIN slots s ON s.area_id = a.id AND s.status = 'active'
            WHERE a.is_active = 1
            GROUP BY a.id, a.name, a.address, a.latitude, a.longitude, s.slot_type
            ORDER BY a.name
        """)
        areas: dict[int, AreaChoice] = {}
        for row in cursor.fetchall():
            area = areas.setdefault(row["id"], AreaChoice(
                id=row["id"], name=row["name"], address=row["address"],
                latitude=row["latitude"], longitude=row["longitude"], active_slots={},
            ))
            if row["slot_type"]:
                area.active_slots[row["slot_type"]] = int(row["n"])
        return list(areas.values())
    finally:
        cursor.close()
        db.close()


@assign_router.post("/preview", response_model=AssignPreview)
def assign_preview(payload: AssignRequest, user: CurrentDriver):
    start_at, end_at = _validated_window(payload)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        matched, ranked = _ranked_for(cursor, payload, start_at, end_at)
        if not ranked:
            raise _no_slot_error(payload, matched)
        fallback, message = _message(matched, ranked[0], payload.vehicle_type)
        return AssignPreview(
            location=payload.location, matched_areas=[a["name"] for a in matched],
            slot=_assigned(ranked[0]), fallback=fallback, message=message,
            radius_km=NEARBY_KM,
            available=[_assigned(s) for s in ranked if s["in_location"]],
            nearby=[_assigned(s) for s in ranked if not s["in_location"]][:10],
        )
    finally:
        cursor.close()
        db.close()


@assign_router.post("/book", response_model=AssignBooking, status_code=201)
def assign_and_book(payload: AssignBookRequest, user: CurrentDriver):
    start_at, end_at = _validated_window(payload)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT plate, vehicle_type FROM vehicles
                          WHERE id = %s AND user_id = %s AND approval_status = 'approved'""",
                       (payload.vehicle_id, user["id"]))
        vehicle = cursor.fetchone()
        if vehicle is None:
            raise HTTPException(status_code=422, detail=(
                "Choose one of your vehicles that the admin has approved. "
                "Add vehicles and their papers under My vehicles."))
        if vehicle["vehicle_type"] != payload.vehicle_type.value:
            raise HTTPException(status_code=422, detail=(
                f"{vehicle['plate']} is a {vehicle['vehicle_type']}, but the search was for "
                f"{payload.vehicle_type.value} slots. Press Find nearest slot again."))
        plate = vehicle["plate"]
        matched, ranked = _ranked_for(cursor, payload, start_at, end_at)
        if payload.slot_id is not None:
            # Only a slot that is still free and in/around the place may be picked.
            ranked = [c for c in ranked if c["id"] == payload.slot_id]
        for candidate in ranked:
            # Lock the slot row, then re-check: another driver may have taken it.
            locked = lock_bookable_slot(cursor, candidate["id"])
            if locked is None or locked["slot_type"] != payload.vehicle_type.value:
                continue
            if find_booking_conflict(cursor, candidate["id"], start_at, end_at):
                continue
            now = utcnow()
            cursor.execute("""
                INSERT INTO bookings
                    (slot_id, vehicle_plate, start_at, end_at, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, 'pending', %s, %s)
            """, (candidate["id"], plate, start_at, end_at, now, now))
            booking_id = cursor.lastrowid
            assign_booking_owner(db, booking_id, user["id"])
            db.commit()
            fallback, message = _message(matched, candidate, payload.vehicle_type)
            if payload.slot_id is not None:
                away = (f", {candidate['distance_km']} km away"
                        if candidate.get("distance_km") is not None else "")
                message = f"You picked {candidate['code']} in {candidate['area_name']}{away}."
            return AssignBooking(
                id=booking_id, user_id=user["id"], location=payload.location,
                matched_areas=[a["name"] for a in matched], slot=_assigned(candidate),
                fallback=fallback, message=message, vehicle_plate=plate,
                # Stored as naive UTC; send it with its timezone for the browser.
                start_at=start_at.replace(tzinfo=timezone.utc),
                end_at=end_at.replace(tzinfo=timezone.utc), status="pending",
            )
        db.rollback()
        if payload.slot_id is not None:
            raise HTTPException(status_code=409, detail=(
                "That slot is no longer free for this time, or it is not in or around "
                f"{_place_label(matched)}. Press Find nearest slot again to refresh the list."
            ))
        raise _no_slot_error(payload, matched)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()

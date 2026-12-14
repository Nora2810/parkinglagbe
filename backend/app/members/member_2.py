"""Humaira Fairuj (23201567): Module 1 F2 and Module 2 F2.

Module 1 F2 - Parking Slot Administration & Type Restrictions (host panel)
    GET    /api/v1/host/slots              list + filters + summary + options
    GET    /api/v1/host/slots/dashboard    overview for the host Dashboard page
    GET    /api/v1/host/slots/place-lookup map position of a typed area (?osm=1 asks OpenStreetMap)
    GET    /api/v1/host/slots/place-search search box on the map (?q=): places to jump to
    GET    /api/v1/host/slots/place-at     the host clicked the map: OpenStreetMap reverse geocoding
                                           suggests Area / Road no. / House; the spot is saved with
                                           the slot (slots.latitude / longitude)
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
    GET    /api/v1/auto-assign/where       name of the place at the driver's GPS
                                           position (OpenStreetMap reverse geocoding)

    The driver types a preferred location ("Dhanmondi", "dhan", "Gulshan 2").
    It is matched against parking area names and addresses (match_areas).
    Candidates are active slots whose type matches the vehicle type and that
    are free for the whole requested window. They are ranked by: inside the
    matched location first, then distance from that location (or from the
    driver, when "Use my current location" sends GPS coordinates), then floor
    level, then slot ID. When the location has no free slot
    the nearest slot in an area around it (within NEARBY_KM) is used; areas
    further away are never offered.

Host Analytics Dashboard & Parking Alerts (host)
    GET    /api/v1/host/analytics?from=&to=   peak hours, most-used slots, revenue per
                                              day / week / month for the chosen dates
    GET    /api/v1/host/analytics/live        parking alerts (full areas, overstaying
                                              vehicles, slots in maintenance) and one
                                              map marker per area: live vacancy,
                                              overstays and revenue
    POST   /api/v1/host/analytics/areas/{id}/locate   look an area up on the map again

    Parking areas are geocoded with the OpenStreetMap Nominatim API (locate_place):
    when an area is created, in the background at start-up for older areas, and
    when the host presses "Find on map" on the slot form. Nominatim's usage policy
    is kept: one request a second, a User-Agent naming the app, answers cached in
    geocode_cache. Without internet the built-in Dhaka list is used. The map is
    drawn with Leaflet and OpenStreetMap tiles. Times use Dhaka time (UTC+6).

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

import json
import logging
import math
import os
import re
import threading
import time as clock
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
logger = logging.getLogger(__name__)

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
    # Town Hall / bus stand, the part people mean by "Mohammadpur" (the old
    # point at Krishi Market made Town Hall look nearer to Lalmatia).
    "Mohammadpur": (23.7605, 90.3630),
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
    """Add slots.road_no / building_name / host_id / hourly_rate / latitude / longitude
    if they do not exist yet, plus the map-location columns and geocode cache."""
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
        # Every slot keeps its own map position, used to measure the distance
        # from a driver's current location when booking (auto-assign):
        #   location_source 'pin'  = the spot the host clicked on the map (never moved)
        #   location_source 'area' = copied from the slot's parking area and kept in
        #                            step with it (see sync_slot_positions)
        if "latitude" not in existing:
            cursor.execute("ALTER TABLE slots ADD COLUMN latitude DOUBLE NULL")
        if "longitude" not in existing:
            cursor.execute("ALTER TABLE slots ADD COLUMN longitude DOUBLE NULL")
        if "location_source" not in existing:
            cursor.execute("ALTER TABLE slots ADD COLUMN location_source VARCHAR(10) NULL")
        # Every vehicle type a slot takes, e.g. "Bike,Car" ('' = only its slot_type).
        if "vehicle_types" not in existing:
            cursor.execute("ALTER TABLE slots ADD COLUMN vehicle_types VARCHAR(60) NOT NULL DEFAULT ''")
        cursor.execute("""SELECT COUNT(*) FROM information_schema.statistics
                          WHERE table_schema = DATABASE() AND table_name = 'slots'
                            AND index_name = 'idx_slots_position'""")
        if not cursor.fetchone()[0]:  # nearby-slot lookups by a latitude/longitude box
            cursor.execute("CREATE INDEX idx_slots_position ON slots (latitude, longitude)")
        # Where each area's map position came from (Analytics map, OpenStreetMap):
        # "osm" = found with the Nominatim API, "dhaka_list" = built-in list.
        cursor.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name = 'parking_areas'
        """)
        area_columns = {str(row[0]).lower() for row in cursor.fetchall()}
        if "location_source" not in area_columns:
            cursor.execute("ALTER TABLE parking_areas ADD COLUMN location_source VARCHAR(20) NULL")
        if "location_label" not in area_columns:
            cursor.execute("ALTER TABLE parking_areas ADD COLUMN location_label VARCHAR(255) NULL")
        # Nominatim answers are kept, so the same place is never asked twice in a row.
        cursor.execute("""CREATE TABLE IF NOT EXISTS geocode_cache (
            cache_key VARCHAR(190) PRIMARY KEY, latitude DOUBLE NULL, longitude DOUBLE NULL,
            label VARCHAR(255) NULL, found BOOLEAN NOT NULL, looked_up_at DATETIME NOT NULL)""")
        # Areas saved without coordinates get them from the Dhaka list if known.
        cursor.execute("SELECT id, name FROM parking_areas WHERE latitude IS NULL OR longitude IS NULL")
        for area_id, name in cursor.fetchall():
            place = known_place(str(name))
            if place:
                cursor.execute("""UPDATE parking_areas SET latitude = %s, longitude = %s,
                                  location_source = 'dhaka_list' WHERE id = %s""",
                               (place[1], place[2], area_id))
        # Slots saved before positions were stored: a slot that already has a
        # point was pinned on the map; every other slot takes its area's point.
        cursor.execute("""UPDATE slots SET location_source = 'pin'
                          WHERE location_source IS NULL AND latitude IS NOT NULL AND longitude IS NOT NULL""")
        sync_slot_positions(cursor)
        db.commit()
    finally:
        cursor.close()
        db.close()
    # Areas not yet looked up on OpenStreetMap are located in the background
    # (one request a second, as Nominatim asks), so start-up is not slowed down.
    if GEOCODING_ON:
        threading.Thread(target=geocode_pending_areas, name="area-geocoder", daemon=True).start()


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
        # A road number ("11", "8A") gets "Road" in front; a road name ("Satmasjid Road") is kept.
        parts.append(road_no if re.search(r"[A-Za-z]{3,}", road_no) else f"Road {road_no}")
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


TYPE_ORDER = [t.value for t in SlotType]

# A slot can take several vehicle types (e.g. Car and Bike). slots.slot_type is
# its main type (used for rates, invoices and analytics); slots.vehicle_types
# lists every type it takes. Older slots have '' there and take only slot_type.
# For a booking, the slot counts as a slot of the vehicle's own type, so the
# fee uses that type's rate (a Bike in a Car+Bike slot pays the Bike rate).
TAKES_TYPE_SQL = "(s.slot_type = %s OR FIND_IN_SET(%s, s.vehicle_types) > 0)"  # type given twice


def slot_vehicle_types(slot: dict) -> list[str]:
    """Every vehicle type this slot takes, in the usual order (Car, Bike, ...)."""
    taken = {t for t in str(slot.get("vehicle_types") or "").split(",") if t}
    taken.add(str(getattr(slot["slot_type"], "value", slot["slot_type"])))
    return [t for t in TYPE_ORDER if t in taken]


def slot_takes(slot: dict, vehicle_type) -> bool:
    """Can a vehicle of this type park in this slot?"""
    return str(getattr(vehicle_type, "value", vehicle_type)) in slot_vehicle_types(slot)


def slot_types_text(slot: dict) -> str:
    """"Car / Bike" for messages."""
    return " / ".join(slot_vehicle_types(slot))


class SlotIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    area: str = Field(min_length=1, max_length=120)
    floor: str = Field(min_length=1, max_length=10)
    # The host ticks one or more vehicle types ("types"). "type" (one type) still
    # works for older callers; the main type is "type", else the first ticked.
    slot_type: SlotType | None = Field(default=None, alias="type")
    vehicle_types: list[SlotType] = Field(default_factory=list, alias="types", max_length=4)
    status: SlotStatus = SlotStatus.ACTIVE
    road_no: str | None = Field(default=None, max_length=30)
    building_name: str | None = Field(default=None, max_length=120)
    # Rate per hour in BDT. The host panel always sends it; None keeps older callers working.
    hourly_rate: Decimal | None = Field(default=None, gt=0, le=100000, max_digits=8, decimal_places=2)
    # Exact spot picked on the map (optional; both or neither).
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def _point(self) -> "SlotIn":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Send both latitude and longitude for the map position, or neither.")
        chosen = {t.value for t in self.vehicle_types}
        if self.slot_type is not None:
            chosen.add(self.slot_type.value)
        if not chosen:
            raise ValueError("Choose at least one vehicle type for this slot.")
        if self.slot_type is None:
            self.slot_type = SlotType(next(t for t in TYPE_ORDER if t in chosen))
        self.vehicle_types = [SlotType(t) for t in TYPE_ORDER if t in chosen]
        return self

    def types_text(self) -> str:
        """What is stored in slots.vehicle_types, e.g. "Car,Bike"."""
        return ",".join(t.value for t in self.vehicle_types)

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
    vehicle_types: list[SlotType] = Field(default_factory=list, alias="types")  # every type it takes
    type_code: str
    status: SlotStatus
    road_no: str | None
    building_name: str | None
    hourly_rate: float | None = None
    latitude: float | None = None     # the slot's map position (used for distances)
    longitude: float | None = None
    location_source: str | None = None  # "pin" = picked on the map, "area" = the area's point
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
    source: str                 # "saved" / "osm" (OpenStreetMap), "dhaka_list" or "unknown"
    label: str | None = None    # place found on OpenStreetMap, e.g. "Dhanmondi, Dhaka"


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
    SELECT s.id, s.code, s.area_id, a.name AS area, s.floor, s.slot_type, s.vehicle_types, s.status,
           s.road_no, s.building_name, s.hourly_rate, s.latitude, s.longitude,
           s.location_source, s.created_at, s.updated_at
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
        floor=row["floor"], type=slot_type, types=[SlotType(t) for t in slot_vehicle_types(row)],
        type_code=slot_type.short_code,
        status=SlotStatus(row["status"]), road_no=row.get("road_no"),
        building_name=row.get("building_name"),
        hourly_rate=float(row["hourly_rate"]) if row.get("hourly_rate") is not None else None,
        latitude=row.get("latitude"), longitude=row.get("longitude"),
        location_source=row.get("location_source"),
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

def sync_slot_positions(cursor, area_id: int | None = None) -> None:
    """Copy each area's map position onto its slots that have no pin of their
    own (location_source 'area' or not set yet). Called at start-up and
    whenever an area's position changes, so distances always use the latest
    point. Pinned slots are never touched."""
    sql = """UPDATE slots s JOIN parking_areas a ON a.id = s.area_id
             SET s.latitude = a.latitude, s.longitude = a.longitude, s.location_source = 'area'
             WHERE (s.location_source IS NULL OR s.location_source = 'area')"""
    if area_id is None:
        cursor.execute(sql)
    else:
        cursor.execute(sql + " AND s.area_id = %s", (area_id,))


def slot_position(picked: tuple[float, float] | None, area: dict) -> tuple[float | None, float | None, str]:
    """(latitude, longitude, location_source) to store for a slot."""
    if picked is not None:
        return round(picked[0], 6), round(picked[1], 6), "pin"
    return area.get("latitude"), area.get("longitude"), "area"


def _picked(payload: "SlotIn") -> tuple[float, float] | None:
    return (payload.latitude, payload.longitude) if payload.latitude is not None else None


def _get_or_create_area(cursor, name: str, picked: tuple[float, float] | None = None) -> dict:
    """Reuse an area with the same name (any case) or create it.

    A new area is located with the OpenStreetMap Nominatim API (locate_place),
    falling back to the built-in Dhaka list, so it can be used for distance
    and shown on the map straight away.
    """
    cursor.execute("""SELECT id, name, latitude, longitude FROM parking_areas
                      WHERE LOWER(name) = LOWER(%s)""", (name,))
    area = cursor.fetchone()
    if area is not None and area["latitude"] is not None and area["longitude"] is not None:
        return area
    found = locate_place(name)
    if found is None and picked is not None:
        # Not on OpenStreetMap by name: use the spot the host picked on the map.
        found = {"latitude": round(picked[0], 6), "longitude": round(picked[1], 6),
                 "source": "host_pin", "label": "Picked on the map by the host"}
    lat, lng = (found["latitude"], found["longitude"]) if found else (None, None)
    source, label = (found["source"], found.get("label")) if found else (None, None)
    if area is None:
        cursor.execute("""
            INSERT INTO parking_areas (name, latitude, longitude, location_source, location_label,
                                       is_active, created_at)
            VALUES (%s, %s, %s, %s, %s, TRUE, %s)
        """, (name, lat, lng, source, label, utcnow()))
        area = {"id": cursor.lastrowid, "name": name, "latitude": lat, "longitude": lng}
    elif found:
        cursor.execute("""UPDATE parking_areas SET latitude = %s, longitude = %s, location_source = %s,
                          location_label = %s WHERE id = %s""", (lat, lng, source, label, area["id"]))
        area.update(latitude=lat, longitude=lng)
        sync_slot_positions(cursor, area["id"])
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
    if slot_type:  # slots that take this vehicle type
        where.append(TAKES_TYPE_SQL)
        params.extend([slot_type.value, slot_type.value])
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
def place_lookup(host: CurrentHost, area: str = Query(..., min_length=1, max_length=120),
                 osm: bool = Query(False, description="Also search OpenStreetMap (Find on map button)")):
    """Coordinates the area would get: saved area first, then (only when the
    host presses "Find on map", never while typing, as Nominatim asks) the
    OpenStreetMap Nominatim API, then the built-in Dhaka list."""
    typed = " ".join(area.split())
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT name, latitude, longitude, location_source, location_label
                          FROM parking_areas WHERE LOWER(name) = LOWER(%s)""", (typed,))
        row = cursor.fetchone()
    finally:
        cursor.close()
        db.close()
    if row and row["latitude"] is not None and row["longitude"] is not None:
        return PlaceLookup(area=typed, name=row["name"], latitude=row["latitude"],
                           longitude=row["longitude"], label=row["location_label"],
                           source="osm" if row["location_source"] == "osm" else "saved")
    if osm:
        found = locate_place(typed)
        if found:
            return PlaceLookup(area=typed, name=row["name"] if row else typed, latitude=found["latitude"],
                               longitude=found["longitude"], source=found["source"], label=found.get("label"))
    place = known_place(typed)
    if place:
        return PlaceLookup(area=typed, name=row["name"] if row else typed,
                           latitude=place[1], longitude=place[2], source="dhaka_list")
    return PlaceLookup(area=typed, name=row["name"] if row else typed,
                       latitude=None, longitude=None, source="unknown")


# Declared before "/{slot_id}" so "place-search" is not read as a slot id.
@host_router.get("/place-search")
def place_search(host: CurrentHost, q: str = Query(..., min_length=2, max_length=120)) -> dict:
    """Search box on the slot form's map: find a place (area, building, road,
    shop...) so the host can jump there and then click the exact spot.
    Runs only when the host presses Search (Nominatim does not allow
    search-as-you-type)."""
    query = " ".join(q.split())
    try:
        return {"query": query, "results": search_places(query)}
    except GeocodingUnavailable:
        raise HTTPException(status_code=503, detail="OpenStreetMap could not be reached. Try again in a moment.")


# Declared before "/{slot_id}" so "place-at" is not read as a slot id.
@host_router.get("/place-at")
def place_at(host: CurrentHost,
             latitude: float = Query(..., ge=-90, le=90),
             longitude: float = Query(..., ge=-180, le=180)) -> dict:
    """The host clicked (or dragged the pin to) a spot on the slot form's map:
    name it with OpenStreetMap reverse geocoding and suggest the form fields
    (Area, Road no., House / building). Existing area names are preferred so a
    click near Dhanmondi reuses the "Dhanmondi" area."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT name FROM parking_areas ORDER BY name")
        existing = [row["name"] for row in cursor.fetchall()]
        db.commit()
    finally:
        cursor.close()
        db.close()
    point = {"latitude": round(latitude, 6), "longitude": round(longitude, 6)}
    try:
        details = reverse_details(latitude, longitude)
    except GeocodingUnavailable:
        raise HTTPException(status_code=503, detail=(
            "OpenStreetMap could not be reached, so the place could not be named. "
            "The pin is kept; type the area yourself."))
    if not details:
        return {**point, "found": False, "area": None, "road_no": None, "building_name": None, "label": None}
    fields = place_fields(details.get("address") or {}, details.get("name"), details.get("category"), existing)
    return {**point, "found": True, **fields}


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
                area = _get_or_create_area(cursor, payload.area, _picked(payload))
                lat, lng, source = slot_position(_picked(payload), area)
                letter = slot_code_letter(area["name"])
                cursor.execute("SELECT code FROM slots WHERE code LIKE %s", (f"{letter}-%",))
                code = next_slot_code(area["name"], [row["code"] for row in cursor.fetchall()])
                now = utcnow()
                cursor.execute("""
                    INSERT INTO slots (code, area_id, floor, slot_type, vehicle_types, status, road_no,
                                       building_name, hourly_rate, latitude, longitude,
                                       location_source, host_id, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (code, area["id"], payload.floor, payload.slot_type.value, payload.types_text(),
                      payload.status.value, payload.road_no, payload.building_name,
                      payload.hourly_rate, lat, lng, source, host["id"], now, now))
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
        area = _get_or_create_area(cursor, payload.area, _picked(payload))
        lat, lng, source = slot_position(_picked(payload), area)
        cursor.execute("""
            UPDATE slots SET area_id = %s, floor = %s, slot_type = %s, vehicle_types = %s, status = %s,
                             road_no = %s, building_name = %s, hourly_rate = %s,
                             latitude = %s, longitude = %s, location_source = %s, updated_at = %s
            WHERE id = %s
        """, (area["id"], payload.floor, payload.slot_type.value, payload.types_text(), payload.status.value,
              payload.road_no, payload.building_name, payload.hourly_rate,
              lat, lng, source, utcnow(), slot_id))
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
    # Optional driver position ("Use my current location": browser GPS, named
    # with OpenStreetMap). Distances are then measured from the driver.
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
    latitude: float | None = None     # the slot's stored position
    longitude: float | None = None
    # Vouchers usable at this slot now for this vehicle type: [{code, label}] (Member 2 vouchers)
    discounts: list[dict] = []


class OccupiedSlot(AssignedSlot):
    # End of the booking that takes it (None = a car is parked with no booking end).
    busy_until: datetime | None = None


class AssignPreview(BaseModel):
    location: str
    matched_areas: list[str]
    slot: AssignedSlot
    fallback: bool
    message: str
    radius_km: float
    available: list[AssignedSlot]      # every free matching slot in the location
    nearby: list[AssignedSlot]         # free matching slots in areas around it
    occupied: list[OccupiedSlot] = []  # taken for that time: red "Full" marks on the map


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


def _occupied_candidates(cursor, vehicle_type: SlotType, start_at: datetime,
                         end_at: datetime) -> list[dict]:
    """Active slots of this type that are taken for the window (a pending or
    confirmed booking, or a car parked there), with when they are taken until.
    Shown as red "Full" marks on the driver's map."""
    cursor.execute("""
        SELECT s.id, s.code, s.area_id, s.floor, s.slot_type, s.vehicle_types, s.road_no, s.building_name,
               a.name AS area_name, a.address,
               COALESCE(s.latitude, a.latitude) AS latitude,
               COALESCE(s.longitude, a.longitude) AS longitude,
               (SELECT MAX(b.end_at) FROM bookings b
                 WHERE b.slot_id = s.id AND b.status IN ('pending', 'confirmed')
                   AND b.start_at < %s AND b.end_at > %s) AS booked_until
        FROM slots s JOIN parking_areas a ON a.id = s.area_id
        WHERE """ + TAKES_TYPE_SQL + """ AND s.status = 'active' AND a.is_active = 1
          AND (EXISTS (
                  SELECT 1 FROM bookings b
                  WHERE b.slot_id = s.id AND b.status IN ('pending', 'confirmed')
                    AND b.start_at < %s AND b.end_at > %s)
               OR EXISTS (
                  SELECT 1 FROM parking_sessions p
                  WHERE p.slot_id = s.id AND p.entry_at < %s
                    AND (p.exit_at IS NULL OR p.exit_at > %s)))
    """, (end_at, start_at, vehicle_type.value, vehicle_type.value, end_at, start_at, end_at, start_at))
    return list(cursor.fetchall())


def _free_candidates(cursor, vehicle_type: SlotType, start_at: datetime,
                     end_at: datetime) -> list[dict]:
    """Active slots that take this vehicle type with no booking or stay overlapping the window."""
    cursor.execute("""
        SELECT s.id, s.code, s.area_id, s.floor, s.slot_type, s.vehicle_types, s.road_no, s.building_name,
               a.name AS area_name, a.address,
               -- the slot's stored position (its pin, or its area's point);
               -- the area is only a safety net for a slot saved by older code
               COALESCE(s.latitude, a.latitude) AS latitude,
               COALESCE(s.longitude, a.longitude) AS longitude
        FROM slots s JOIN parking_areas a ON a.id = s.area_id
        WHERE """ + TAKES_TYPE_SQL + """ AND s.status = 'active' AND a.is_active = 1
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
    """, (vehicle_type.value, vehicle_type.value, end_at, start_at, end_at, start_at))
    return list(cursor.fetchall())


def _validated_window(payload: AssignRequest) -> tuple[datetime, datetime]:
    start_at = normalize_datetime(payload.start_at)
    end_at = normalize_datetime(payload.end_at)
    validate_booking_window(start_at, end_at)
    return start_at, end_at


def _matched_location(cursor, payload: AssignRequest) -> list[dict]:
    cursor.execute("""SELECT id, name, address, latitude, longitude
                      FROM parking_areas WHERE is_active = 1 ORDER BY name""")
    areas = list(cursor.fetchall())
    matched = match_areas(payload.location, areas)
    if not matched and payload.latitude is not None and payload.longitude is not None:
        # The place name came from the driver's GPS position and matches no area
        # name: use the areas around the driver instead.
        matched = areas_near(areas, payload.latitude, payload.longitude)
        if not matched:
            raise HTTPException(status_code=404, detail=(
                f"No parking area within {NEARBY_KM:g} km of your current location. "
                "Type a place name instead, e.g. Dhanmondi."))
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
    candidates = _free_candidates(cursor, payload.vehicle_type, start_at, end_at)
    ranked = rank_candidates(candidates, {a["id"] for a in matched}, _origin(payload, matched))
    return matched, within_reach(ranked)


def _origin(payload: AssignRequest, matched: list[dict]) -> tuple[float, float] | None:
    """Where distances are measured from: the driver's position, else the
    centre of the matched areas that have coordinates."""
    if payload.latitude is not None and payload.longitude is not None:
        return (payload.latitude, payload.longitude)
    points = [(float(a["latitude"]), float(a["longitude"])) for a in matched
              if a["latitude"] is not None and a["longitude"] is not None]
    return (sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points)) if points else None


def _occupied_around(cursor, payload: AssignRequest, matched: list[dict],
                     start_at: datetime, end_at: datetime, limit: int = 20) -> list["OccupiedSlot"]:
    """Taken slots in and around the place for the window, nearest first."""
    taken = _occupied_candidates(cursor, payload.vehicle_type, start_at, end_at)
    ranked = within_reach(rank_candidates(taken, {a["id"] for a in matched}, _origin(payload, matched)))
    return [OccupiedSlot(**_assigned(s).model_dump(),
                         busy_until=s["booked_until"].replace(tzinfo=timezone.utc) if s.get("booked_until") else None)
            for s in ranked[:limit]]


def _assigned(slot: dict) -> AssignedSlot:
    if slot.get("road_no") or slot.get("building_name"):
        address = address_label(slot["area_name"], slot.get("road_no"), slot.get("building_name"))
    else:
        address = slot.get("address")
    return AssignedSlot(
        id=slot["id"], code=slot["code"], area_id=slot["area_id"], area_name=slot["area_name"],
        address=address, floor=slot["floor"], type=SlotType(slot["slot_type"]),
        distance_km=slot.get("distance_km"), in_location=bool(slot.get("in_location")),
        latitude=slot.get("latitude"), longitude=slot.get("longitude"),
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
        occupied = _occupied_around(cursor, payload, matched, start_at, end_at)
        if not ranked:
            error = _no_slot_error(payload, matched)
            # The map still shows why: every slot around is full.
            raise HTTPException(status_code=error.status_code, detail={
                "message": error.detail, "occupied": jsonable_encoder(occupied)})
        fallback, message = _message(matched, ranked[0], payload.vehicle_type)
        available = [_assigned(s) for s in ranked if s["in_location"]]
        nearby = [_assigned(s) for s in ranked if not s["in_location"]][:10]
        chosen = _assigned(ranked[0])
        # Show which slots have a voucher the driver can use (only the offering host's slots).
        offers = slot_discounts(cursor, [s.id for s in available + nearby], payload.vehicle_type.value)
        for s in [chosen, *available, *nearby]:
            s.discounts = offers.get(s.id, [])
        return AssignPreview(
            occupied=occupied,
            location=payload.location, matched_areas=[a["name"] for a in matched],
            slot=chosen, fallback=fallback, message=message,
            radius_km=NEARBY_KM, available=available, nearby=nearby,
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
            if locked is None or not slot_takes(locked, payload.vehicle_type):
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


# ===========================================================================
# Host Analytics Dashboard & Parking Alerts (with OpenStreetMap geocoding)
# ===========================================================================
#
# Locations: parking areas are geocoded with the OpenStreetMap Nominatim API
# (https://nominatim.org). Nominatim's usage policy is followed: at most one
# request a second, a User-Agent naming the app, answers cached in
# geocode_cache, and no look-ups while the user is still typing. When the API
# cannot be reached, the built-in Dhaka list is used instead.

analytics_router = APIRouter(prefix="/api/v1/host/analytics", tags=["member 2: host analytics"])

NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org").rstrip("/")
GEOCODING_ON = os.getenv("GEOCODING", "nominatim").strip().lower() not in {"off", "none", "0", "false"}
GEOCODER_USER_AGENT = "ParkingLagbe/0.1 (CSE471 student project)"
DHAKA_CENTRE = (23.7806, 90.4070)
DHAKA_RADIUS_KM = 60.0          # results further away are not "in Dhaka" and are ignored
LIST_MATCH_KM = 5.0             # an OSM result must be this close to the Dhaka-list point
NOT_FOUND_RETRY = timedelta(days=7)
DHAKA_TZ = timezone(timedelta(hours=6), "Asia/Dhaka")  # Bangladesh: UTC+6, no daylight saving
MAX_RANGE_DAYS = 366
ALMOST_FULL = 0.8               # an area this full (or more) is flagged as almost full

_geo_lock = threading.Lock()
_geo_last_call = 0.0


class GeocodingUnavailable(Exception):
    """Nominatim could not be reached (no internet, timeout, error status)."""


def _nominatim(path: str, params: dict) -> Any:
    """One call to the Nominatim API, at most one per second across the server."""
    global _geo_last_call
    if not GEOCODING_ON:
        raise GeocodingUnavailable("Geocoding is turned off (GEOCODING=off).")
    with _geo_lock:
        for attempt in (1, 2):  # one retry when the connection is slow or drops
            wait = _geo_last_call + 1.1 - clock.monotonic()
            if wait > 0:
                clock.sleep(wait)
            try:
                response = httpx.get(f"{NOMINATIM_URL}/{path}",
                                     params={**params, "format": "jsonv2", "accept-language": "en"},
                                     headers={"User-Agent": GEOCODER_USER_AGENT}, timeout=10.0)
                response.raise_for_status()
                return response.json()
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                if attempt == 2:
                    logger.warning("Nominatim %s failed: %s", path, exc)
                    raise GeocodingUnavailable(str(exc)) from exc
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("Nominatim %s failed: %s", path, exc)
                raise GeocodingUnavailable(str(exc)) from exc
            finally:
                _geo_last_call = clock.monotonic()


def _cache_get(key: str) -> dict | None:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT latitude, longitude, label, found, looked_up_at
                          FROM geocode_cache WHERE cache_key = %s""", (key[:190],))
        row = cursor.fetchone()
        db.commit()
    finally:
        cursor.close()
        db.close()
    if row is None or (not row["found"] and utcnow() - row["looked_up_at"] > NOT_FOUND_RETRY):
        return None
    return row


def _cache_put(key: str, result: dict | None) -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""INSERT INTO geocode_cache (cache_key, latitude, longitude, label, found, looked_up_at)
                          VALUES (%s, %s, %s, %s, %s, %s)
                          ON DUPLICATE KEY UPDATE latitude = VALUES(latitude), longitude = VALUES(longitude),
                              label = VALUES(label), found = VALUES(found), looked_up_at = VALUES(looked_up_at)""",
                       (key[:190], result and result["latitude"], result and result["longitude"],
                        result and (result.get("label") or "")[:255], result is not None, utcnow()))
        db.commit()
    finally:
        cursor.close()
        db.close()


def pick_best_result(results: list[dict], near: tuple[float, float] | None = None,
                     max_km: float = DHAKA_RADIUS_KM) -> dict | None:
    """Choose the Nominatim search result that names an area.

    Areas (category place/boundary, e.g. suburb "Dhanmondi") beat single
    buildings or bus stops with the same name; then higher importance wins.
    Results further than max_km from `near` (default: Dhaka centre) are dropped.
    Returns {"latitude", "longitude", "label"} or None.
    """
    centre = near or DHAKA_CENTRE
    usable = []
    for r in results or []:
        try:
            lat, lng = float(r["lat"]), float(r["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if haversine_km(centre[0], centre[1], lat, lng) > max_km:
            continue
        is_area = r.get("category") in {"place", "boundary"}
        usable.append((not is_area, -float(r.get("importance") or 0), lat, lng, r))
    if not usable:
        return None
    _, _, lat, lng, best = min(usable, key=lambda u: u[:2])
    label = best.get("display_name") or best.get("name") or ""
    return {"latitude": round(lat, 6), "longitude": round(lng, 6), "label": short_label(label)}


def short_label(display_name: str, parts: int = 3) -> str:
    """'Dhanmondi, Dhaka, Dhaka Metropolitan, ..., Bangladesh' -> 'Dhanmondi, Dhaka, Dhaka Metropolitan'."""
    return ", ".join([p.strip() for p in str(display_name).split(",") if p.strip()][:parts])


def place_name_from_address(address: dict) -> str | None:
    """Neighbourhood name from a Nominatim reverse result (suburb first)."""
    for key in ("suburb", "neighbourhood", "quarter", "city_district", "residential", "road", "city"):
        value = (address or {}).get(key)
        if value:
            return str(value)
    return None


AREA_KEYS = ("suburb", "neighbourhood", "quarter", "city_district", "residential", "town", "village", "city")
ROAD_NO_RE = re.compile(r"^(?:road|rd\.?)\s*(?:no\.?|#)?\s*([0-9][\w/-]*)$", re.IGNORECASE)


def place_fields(address: dict, name: str | None, category: str | None,
                 existing_areas: list[str]) -> dict:
    """Form fields from a Nominatim reverse result.

    area: an address part that is already a saved area name, else one in the
    built-in Dhaka list (its list spelling), else the suburb / neighbourhood.
    road_no: "Road 8A" -> "8A"; a named road ("Satmasjid Road") is kept whole.
    building_name: the building / shop name, else "House <number>".
    """
    parts = [str(address[k]) for k in AREA_KEYS if address.get(k)]
    saved = {normalize_place(a): a for a in existing_areas}
    area = next((saved[normalize_place(p)] for p in parts if normalize_place(p) in saved), None)
    if area is None:
        listed = next((known_place(p) for p in parts if known_place(p)), None)
        area = listed[0] if listed else (parts[0] if parts else None)
    road = address.get("road")
    road_no = None
    if road:
        m = ROAD_NO_RE.match(str(road).strip())
        road_no = (m.group(1) if m else str(road).strip())[:30]
    building = None
    if name and category in {"building", "amenity", "shop", "office", "tourism", "leisure"}:
        building = str(name)
    elif address.get("building"):
        building = str(address["building"])
    elif address.get("house_number"):
        building = f"House {address['house_number']}"
    label = ", ".join(x for x in (building, road and str(road), area) if x)
    return {"area": area[:120] if area else None, "road_no": road_no,
            "building_name": building[:120] if building else None, "label": label or None}


def reverse_details(latitude: float, longitude: float) -> dict | None:
    """Building-level Nominatim reverse result (address parts, name, category),
    cached by ~1 m. None = nothing there. Raises GeocodingUnavailable."""
    lat, lng = round(latitude, 5), round(longitude, 5)
    key = f"reverse18:{lat:.5f},{lng:.5f}"
    cached = _cache_get(key)
    if cached is not None:
        if not cached["found"]:
            return None
        try:
            return json.loads(cached["label"])
        except (TypeError, ValueError):
            pass  # unreadable cache entry: ask again
    data = _nominatim("reverse", {"lat": lat, "lon": lng, "zoom": 18, "addressdetails": 1})
    if not isinstance(data, dict) or data.get("error") or not data.get("address"):
        _cache_put(key, None)
        return None
    keep = {k: str(v)[:60] for k, v in data["address"].items()
            if k in AREA_KEYS or k in {"road", "house_number", "building"}}
    details = {"address": keep, "name": (data.get("name") or "")[:60] or None, "category": data.get("category")}
    text = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
    if len(text) > 255:  # the cache column holds 255 characters: keep the parts the form uses
        details["address"] = {k: v for k, v in keep.items()
                              if k in {"road", "house_number", "building", "suburb", "neighbourhood"}}
        text = json.dumps(details, ensure_ascii=False, separators=(",", ":"))[:255]
    _cache_put(key, {"latitude": lat, "longitude": lng, "label": text})
    return details


def geocode_search(query: str, near: tuple[float, float] | None = None,
                   max_km: float = DHAKA_RADIUS_KM) -> dict | None:
    """Coordinates of a place name in Bangladesh (cached). None = not found.
    Raises GeocodingUnavailable when the API cannot be reached."""
    key = f"search:{normalize_place(query)}"
    cached = _cache_get(key)
    if cached is not None:
        if not cached["found"]:
            return None
        hit = {"latitude": cached["latitude"], "longitude": cached["longitude"], "label": cached["label"]}
    else:
        results = _nominatim("search", {"q": query, "countrycodes": "bd", "limit": 5,
                                        "viewbox": DHAKA_VIEWBOX})
        hit = pick_best_result(results, None, DHAKA_RADIUS_KM)
        _cache_put(key, hit)
        if hit is None:
            return None
    if near and haversine_km(near[0], near[1], hit["latitude"], hit["longitude"]) > max_km:
        return None
    return hit


# Dhaka region box (west, north, east, south): search results inside it come first.
DHAKA_VIEWBOX = "90.20,23.95,90.60,23.60"
SEARCH_MEMO_SECONDS = 24 * 3600
_search_memo: dict[str, tuple[float, list[dict]]] = {}


def search_results(results: list[dict], limit: int = 6) -> list[dict]:
    """Map-search hits near Dhaka, in Nominatim's relevance order.

    Each hit: name, label (short address), latitude/longitude, kind
    ("area" for suburbs/neighbourhoods, otherwise "place") and bbox
    [south, north, west, east] so the map can show a whole area."""
    hits, seen = [], set()
    for r in results or []:
        try:
            lat, lng = float(r["lat"]), float(r["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if haversine_km(DHAKA_CENTRE[0], DHAKA_CENTRE[1], lat, lng) > DHAKA_RADIUS_KM:
            continue
        label = short_label(r.get("display_name") or "", 4)
        if label in seen:
            continue
        seen.add(label)
        try:
            bbox = [float(x) for x in r.get("boundingbox") or []][:4] or None
        except (TypeError, ValueError):
            bbox = None
        hits.append({
            "name": r.get("name") or label.split(",")[0],
            "label": label,
            "latitude": round(lat, 6), "longitude": round(lng, 6),
            "kind": "area" if r.get("category") in {"place", "boundary"} else "place",
            "bbox": bbox if bbox and len(bbox) == 4 else None,
        })
        if len(hits) >= limit:
            break
    return hits


def search_places(query: str) -> list[dict]:
    """Places matching a search typed on the slot map (Dhaka region first).
    Kept in memory for a day so repeated searches do not call the API again.
    Raises GeocodingUnavailable when the API cannot be reached."""
    key = normalize_place(query)
    memo = _search_memo.get(key)
    if memo and clock.monotonic() - memo[0] < SEARCH_MEMO_SECONDS:
        return memo[1]
    # The live API is fussy: for "Jamuna Future Park" limit=10, countrycodes
    # alone or bounded=0 all returned nothing while limit=5 + Dhaka box found it.
    # So: Bangladesh + Dhaka box first, then the Dhaka box alone if nothing
    # near Dhaka came back. Results over 60 km from Dhaka are always dropped.
    hits: list[dict] = []
    for extra in ({"countrycodes": "bd"}, {}):
        results = _nominatim("search", {"q": query, "limit": 5, "viewbox": DHAKA_VIEWBOX, **extra})
        hits = search_results(results if isinstance(results, list) else [])
        if hits:
            break
    if len(_search_memo) > 500:  # keep the memory use small
        _search_memo.clear()
    _search_memo[key] = (clock.monotonic(), hits)
    return hits


NAME_NEAR_KM = 2.0  # a position is named after an area centre at most this far away
DETAIL_KEYS = ("neighbourhood", "quarter", "residential", "suburb")


def name_position(latitude: float, longitude: float,
                  places: list[tuple[str, float, float]], address: dict | None) -> dict:
    """Name a driver's position for "Preferred location".

    OpenStreetMap's neighbourhoods do not follow the names people use in Dhaka
    (it files Mohammadpur Town Hall under "Lalmatia" and Krishi Market under
    "Shyamoli"), so the nearest area centre wins: the built-in Dhaka list
    plus the saved parking areas. That also makes the name match an area that
    has slots. OpenStreetMap's local name is kept as `detail` (e.g. Bashbari),
    and is the name itself when no area centre is within NAME_NEAR_KM.
    """
    best = None
    for name, plat, plng in places:
        km = haversine_km(latitude, longitude, plat, plng)
        if best is None or km < best[0]:
            best = (km, name)
    address = address or {}
    if best and best[0] <= NAME_NEAR_KM:
        name = best[1]
        detail = next((str(address[k]) for k in DETAIL_KEYS
                       if address.get(k) and normalize_place(str(address[k])) != normalize_place(name)), None)
        return {"name": name, "detail": detail, "source": "nearest_area", "km": round(best[0], 2)}
    osm = place_name_from_address(address)
    return {"name": osm, "detail": None, "source": "osm" if osm else None, "km": None}


def locate_place(name: str) -> dict | None:
    """Where an area is: OpenStreetMap first, then the built-in Dhaka list.

    Returns {"latitude", "longitude", "source": "osm" | "dhaka_list", "label"} or None.
    A known Dhaka name only takes the OpenStreetMap point when it lies within
    LIST_MATCH_KM of the list point (guards against a same-named place elsewhere).
    """
    listed = known_place(name)
    near = (listed[1], listed[2]) if listed else None
    max_km = LIST_MATCH_KM if listed else DHAKA_RADIUS_KM
    queries = [f"{name}, Dhaka"]
    if listed and normalize_place(listed[0]) != normalize_place(name):
        queries.append(f"{listed[0]}, Dhaka")
    try:
        for query in queries:
            hit = geocode_search(query, near, max_km)
            if hit:
                return {**hit, "source": "osm"}
    except GeocodingUnavailable:
        pass
    if listed:
        return {"latitude": listed[1], "longitude": listed[2], "source": "dhaka_list",
                "label": f"{listed[0]} (built-in Dhaka list)"}
    return None


def geocode_pending_areas(limit: int = 50, delay: float = 5.0) -> int:
    """Locate, with OpenStreetMap, areas that are not located there yet.
    Runs in a background thread at start-up; stops if the API is unreachable.
    Each step uses a short-lived connection, so no transaction stays open on
    parking_areas while waiting for the API (that would hold up schema changes)."""
    clock.sleep(delay)  # let the server finish starting first
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)
        try:
            cursor.execute("""SELECT id, name FROM parking_areas
                              WHERE location_source IS NULL
                                 OR location_source NOT IN ('osm', 'host_pin')  -- never move a host's pin
                              ORDER BY id LIMIT %s""", (limit,))
            areas = list(cursor.fetchall())
            db.commit()
        finally:
            cursor.close()
            db.close()
    except Exception:  # database not reachable: nothing to do
        logger.warning("Background area geocoding skipped: database not reachable")
        return 0
    done = 0
    for area in areas:
        listed = known_place(area["name"])
        try:
            hit = geocode_search(f"{area['name']}, Dhaka", (listed[1], listed[2]) if listed else None,
                                 LIST_MATCH_KM if listed else DHAKA_RADIUS_KM)
        except GeocodingUnavailable:
            break
        except Exception:
            logger.exception("Background area geocoding stopped")
            break
        if not hit:
            continue
        try:
            db = get_db()
            cursor = db.cursor()
            try:
                cursor.execute("""UPDATE parking_areas SET latitude = %s, longitude = %s,
                                  location_source = 'osm', location_label = %s WHERE id = %s""",
                               (hit["latitude"], hit["longitude"], hit["label"], area["id"]))
                sync_slot_positions(cursor, area["id"])
                db.commit()
                done += 1
            finally:
                cursor.close()
                db.close()
        except Exception:
            logger.exception("Could not save the map position of area %s", area["id"])
            break
    if done:
        logger.info("Located %s parking area(s) with OpenStreetMap.", done)
    return done


def areas_near(areas: list[dict], latitude: float, longitude: float,
               radius_km: float = NEARBY_KM) -> list[dict]:
    """Areas with coordinates within radius_km of a point, nearest first."""
    out = []
    for a in areas:
        if a.get("latitude") is None or a.get("longitude") is None:
            continue
        km = haversine_km(latitude, longitude, float(a["latitude"]), float(a["longitude"]))
        if km <= radius_km:
            out.append((km, a))
    return [a for _, a in sorted(out, key=lambda pair: pair[0])]


# ---------------------------------------------------------------------------
# Analytics helpers (pure; unit tested)
# ---------------------------------------------------------------------------


def local_range(date_from: date | None, date_to: date | None, today: date) -> tuple[date, date]:
    """Dates chosen by the host (Dhaka time). Default: the last 30 days."""
    end = date_to or today
    start = date_from or (end - timedelta(days=29))
    if start > end:
        raise HTTPException(status_code=422, detail="The From date must be on or before the To date.")
    if (end - start).days + 1 > MAX_RANGE_DAYS: # range can go up to 366 days. (1 year) for revenue and occupancy reports
        raise HTTPException(status_code=422, detail=f"Choose at most {MAX_RANGE_DAYS} days.")
    return start, end


def utc_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """[start 00:00, day after end 00:00) in Dhaka time, as naive UTC for MySQL."""
    def to_utc(d: date) -> datetime:
        return datetime.combine(d, time.min, DHAKA_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    return to_utc(start), to_utc(end + timedelta(days=1))


def to_local(value: datetime) -> datetime:
    """Naive UTC from MySQL -> Dhaka time."""
    return value.replace(tzinfo=timezone.utc).astimezone(DHAKA_TZ)

#peak hour bars
def hours_touched(start: datetime, end: datetime, cap: int = 24 * MAX_RANGE_DAYS) -> list[int]:
    """Hours of the day (0-23, Dhaka time) a stay from start to end (naive UTC) covers."""
    if end <= start:
        return []
    h = to_local(start).replace(minute=0, second=0, microsecond=0)
    stop = to_local(end)
    out = []
    while h < stop and len(out) < cap:
        out.append(h.hour)
        h += timedelta(hours=1)
    return out


def hour_label(hour: int) -> str:
    return f"{(hour % 12) or 12} {'AM' if hour < 12 else 'PM'}"


def week_start(d: date) -> date:
    """Weeks run Saturday to Friday, as in Bangladesh."""
    return d - timedelta(days=(d.weekday() - 5) % 7)

#the revenue chart data for the host analytics dashboard.
def revenue_series(rows: list[dict], start: date, end: date) -> dict:
    """Paid amounts grouped per day, per week and per month (Dhaka time), zeros included."""
    daily = {start + timedelta(days=i): Decimal("0") for i in range((end - start).days + 1)}
    for r in rows:
        day = to_local(r["paid_at"]).date()
        if day in daily:
            daily[day] += Decimal(str(r["amount"]))
    weekly: dict[date, Decimal] = {}
    monthly: dict[tuple[int, int], Decimal] = {}
    for day, amount in daily.items():
        weekly[week_start(day)] = weekly.get(week_start(day), Decimal("0")) + amount
        monthly[(day.year, day.month)] = monthly.get((day.year, day.month), Decimal("0")) + amount
    return {
        "daily": [{"label": d.strftime("%d %b"), "date": d.isoformat(), "amount": float(a)}
                  for d, a in daily.items()],
        "weekly": [{"label": period_label(max(w, start), min(w + timedelta(days=6), end)),
                    "date": max(w, start).isoformat(), "amount": float(a)} for w, a in weekly.items()],
        "monthly": [{"label": date(y, m, 1).strftime("%b %Y"), "date": date(y, m, 1).isoformat(),
                     "amount": float(a)} for (y, m), a in monthly.items()],
    }


def period_label(first: date, last: date) -> str:
    """'05 Dec – 11 Dec', or just '13 Nov' for a one-day part of a week."""
    return first.strftime("%d %b") if first == last else f"{first.strftime('%d %b')} – {last.strftime('%d %b')}"


def area_status(active: int, occupied: int) -> str:
    """full / almost_full / ok, or closed when every slot is in maintenance."""
    if active <= 0:
        return "closed"
    if occupied >= active:
        return "full"
    if occupied / active >= ALMOST_FULL:
        return "almost_full"
    return "ok"


# ---------------------------------------------------------------------------
# Analytics queries
# ---------------------------------------------------------------------------

# Money received, per slot: Member 4's payments table plus older payments kept
# only on the booking / fine row (same rules as Member 4's payment history).
REVENUE_ROWS = """
    SELECT r.slot_id, r.kind, r.amount, r.paid_at FROM (
        SELECT COALESCE(b.slot_id, x.slot_id, w.slot_id) AS slot_id, p.kind, p.amount,
               COALESCE(p.paid_at, p.created_at) AS paid_at
        FROM payments p
        LEFT JOIN bookings b ON p.kind = 'booking' AND b.id = p.ref_id
        LEFT JOIN violations x ON p.kind = 'fine' AND x.id = p.ref_id
        LEFT JOIN parking_sessions w ON p.kind = 'walkin' AND w.id = p.ref_id
        WHERE p.status = 'paid'
        UNION ALL
        SELECT b.slot_id, 'booking' AS kind, d.amount, d.paid_at
        FROM bookings b JOIN prebooking_details d ON d.booking_id = b.id
        WHERE d.payment_status = 'paid' AND d.paid_at IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'booking' AND p.ref_id = b.id
                          AND p.status IN ('paid', 'refund_due'))
        UNION ALL
        SELECT x.slot_id, 'fine' AS kind, x.amount, x.paid_at
        FROM violations x
        WHERE x.status = 'paid' AND x.paid_at IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'fine' AND p.ref_id = x.id
                          AND p.status IN ('paid', 'refund_due'))
    ) r
    WHERE r.paid_at >= %s AND r.paid_at < %s
"""

# Time a slot was in use: attendant-recorded stays (entry to exit, or until
# now if still parked) plus confirmed bookings nobody checked in for yet.
USAGE_ROWS = """
    SELECT ps.slot_id, ps.entry_at AS start_at, CAST(COALESCE(ps.exit_at, %s) AS DATETIME) AS end_at
    FROM parking_sessions ps
    WHERE ps.entry_at < %s AND COALESCE(ps.exit_at, %s) > %s
    UNION ALL
    SELECT b.slot_id, b.start_at, b.end_at
    FROM bookings b
    WHERE b.status = 'confirmed' AND b.start_at < %s AND b.end_at > %s
      AND NOT EXISTS (SELECT 1 FROM parking_sessions ps WHERE ps.booking_id = b.id)
"""


def _revenue_rows(cursor, start_utc: datetime, end_utc: datetime) -> list[dict]:
    cursor.execute(REVENUE_ROWS, (start_utc, end_utc))
    return list(cursor.fetchall())


def _money(rows: list[dict]) -> float:
    return float(sum((Decimal(str(r["amount"])) for r in rows), Decimal("0")))


@analytics_router.get("")
def host_analytics(
    host: CurrentHost,
    date_from: date | None = Query(None, alias="from", description="First day (Dhaka time), YYYY-MM-DD"),
    date_to: date | None = Query(None, alias="to", description="Last day (Dhaka time), YYYY-MM-DD"),
) -> dict:
    """Peak hours, most-used slots and daily / weekly / monthly revenue for the
    chosen dates. Covers the same slots as the Parking Slots list."""
    now = utcnow()
    today = to_local(now).date()
    start, end = local_range(date_from, date_to, today)
    start_utc, end_utc = utc_bounds(start, end)
    usage_end = min(end_utc, now)  # usage only counts time that has already passed

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        revenue = _revenue_rows(cursor, start_utc, end_utc)
        # Fixed cards: today, this week (from Saturday) and this month so far.
        first = min(week_start(today), today.replace(day=1))
        recent = _revenue_rows(cursor, utc_bounds(first, today)[0], now + timedelta(minutes=1))
        usage: list[dict] = []
        if usage_end > start_utc:
            cursor.execute(USAGE_ROWS, (now, usage_end, now, start_utc, usage_end, start_utc))
            usage = list(cursor.fetchall())
        cursor.execute("""SELECT s.id, s.code, s.floor, s.slot_type, s.status, a.name AS area
                          FROM slots s JOIN parking_areas a ON a.id = s.area_id""")
        slots = {int(r["id"]): r for r in cursor.fetchall()}
    finally:
        cursor.close()
        db.close()

    # Peak hours and per-slot use (stays clipped to the chosen dates).
    hours = [0] * 24
    per_slot: dict[int, dict] = {}
    for u in usage:
        s, e = max(u["start_at"], start_utc), min(u["end_at"], usage_end)
        if e <= s:
            continue
        for h in hours_touched(s, e): #calculates parking slots used in a hour
            hours[h] += 1
        stat = per_slot.setdefault(int(u["slot_id"]), {"uses": 0, "hours": 0.0, "revenue": Decimal("0")})
        stat["uses"] += 1
        stat["hours"] += (e - s).total_seconds() / 3600
    for r in revenue:
        if r["slot_id"] is not None:
            stat = per_slot.setdefault(int(r["slot_id"]), {"uses": 0, "hours": 0.0, "revenue": Decimal("0")})
            stat["revenue"] += Decimal(str(r["amount"]))

    top = sorted(((sid, st) for sid, st in per_slot.items() if sid in slots and st["uses"] > 0),
                 key=lambda pair: (-pair[1]["uses"], -pair[1]["hours"], slots[pair[0]]["code"]))[:8] # calculates top 8 busiest slots
    busiest = max(range(24), key=lambda h: hours[h]) if any(hours) else None

    def in_days(first_day: date) -> float:
        lo = utc_bounds(first_day, today)[0]
        return _money([r for r in recent if r["paid_at"] >= lo])

    return {
        "range": {"from": start.isoformat(), "to": end.isoformat(), "days": (end - start).days + 1,
                  "timezone": "Asia/Dhaka (UTC+6)"},
        "currency": "BDT",
        "revenue": {
            "total": _money(revenue),
            "by_kind": {kind: _money([r for r in revenue if r["kind"] == kind])
                        for kind in ("booking", "fine", "walkin")},
            "payments": len(revenue),
            "today": in_days(today), "this_week": in_days(week_start(today)),
            "this_month": in_days(today.replace(day=1)),
            **revenue_series(revenue, start, end),
        },
        "peak_hours": [{"hour": h, "label": hour_label(h), "count": hours[h]} for h in range(24)],
        "busiest_hour": None if busiest is None else {"hour": busiest, "label": hour_label(busiest),
                                                      "count": hours[busiest]},
        "usage": {"stays": sum(st["uses"] for st in per_slot.values()),
                  "hours": round(sum(st["hours"] for st in per_slot.values()), 1),
                  "slots_used": sum(1 for st in per_slot.values() if st["uses"] > 0)},
        "top_slots": [{"slot_id": sid, "code": slots[sid]["code"], "area": slots[sid]["area"],
                       "floor": slots[sid]["floor"], "type": slots[sid]["slot_type"],
                       "status": slots[sid]["status"], "uses": st["uses"],
                       "hours": round(st["hours"], 1), "revenue": float(st["revenue"])}
                      for sid, st in top],
    }


@analytics_router.get("/live")
def host_live(
    host: CurrentHost,
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
) -> dict:
    """Parking alerts (full areas, overstaying vehicles, slots in maintenance)
    and one map marker per area with its live vacancy, overstays and revenue
    for the chosen dates."""
    now = utcnow()
    start, end = local_range(date_from, date_to, to_local(now).date())
    start_utc, end_utc = utc_bounds(start, end)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT s.id, s.code, s.floor, s.slot_type, s.status, s.updated_at,
                   a.id AS area_id, a.name AS area, a.latitude, a.longitude,
                   a.location_source, a.location_label,
                   EXISTS (SELECT 1 FROM parking_sessions ps
                           WHERE ps.slot_id = s.id AND ps.exit_at IS NULL) AS parked,
                   EXISTS (SELECT 1 FROM bookings b WHERE b.slot_id = s.id
                           AND b.status IN ('pending', 'confirmed')
                           AND b.start_at <= %s AND b.end_at > %s) AS reserved
            FROM slots s JOIN parking_areas a ON a.id = s.area_id
            ORDER BY a.name, s.code""", (now, now)) #get all slots
        slots = list(cursor.fetchall())
        cursor.execute("""
            SELECT ps.id AS session_id, ps.slot_id, ps.vehicle_plate, ps.entry_at,
                   b.end_at AS booking_end, s.code AS slot_code, a.name AS area,
                   u.full_name AS driver_name
            FROM parking_sessions ps
            JOIN bookings b ON b.id = ps.booking_id
            JOIN slots s ON s.id = ps.slot_id JOIN parking_areas a ON a.id = s.area_id
            LEFT JOIN booking_owners o ON o.booking_id = b.id
            LEFT JOIN users u ON u.id = o.user_id
            WHERE ps.exit_at IS NULL AND b.end_at < %s
            ORDER BY b.end_at""", (now,)) #finding overstaying vehicles (parked after booking end time)
        overstays = list(cursor.fetchall())
        revenue = _revenue_rows(cursor, start_utc, end_utc)
    finally:
        cursor.close()
        db.close()

    slot_area = {int(s["id"]): int(s["area_id"]) for s in slots}
    areas: dict[int, dict] = {}
    for s in slots:
        a = areas.setdefault(int(s["area_id"]), {
            "id": int(s["area_id"]), "name": s["area"],
            "latitude": s["latitude"], "longitude": s["longitude"],
            "location_source": s["location_source"] or ("dhaka_list" if s["latitude"] is not None else None),
            "location_label": s["location_label"],
            "slots": 0, "active": 0, "maintenance": 0, "occupied": 0, "overstays": 0,
            "revenue": Decimal("0")})
        a["slots"] += 1
        if s["status"] == SlotStatus.MAINTENANCE.value:
            a["maintenance"] += 1
        else:
            a["active"] += 1
            if s["parked"] or s["reserved"]:
                a["occupied"] += 1
    for o in overstays:
        area_id = slot_area.get(int(o["slot_id"]))
        if area_id in areas:
            areas[area_id]["overstays"] += 1
    for r in revenue:
        area_id = slot_area.get(int(r["slot_id"])) if r["slot_id"] is not None else None
        if area_id in areas:
            areas[area_id]["revenue"] += Decimal(str(r["amount"]))

    out_areas = []
    for a in areas.values():
        status = area_status(a["active"], a["occupied"])
        problems = []
        if status == "full":
            problems.append("full")
        if a["overstays"]:
            problems.append(f"{a['overstays']} overstaying")
        if a["maintenance"]:
            problems.append(f"{a['maintenance']} in maintenance")
        out_areas.append({**a, "revenue": float(a["revenue"]),
                          "vacant": max(0, a["active"] - a["occupied"]),
                          "occupancy": round(a["occupied"] / a["active"], 2) if a["active"] else None,
                          "status": status, "problems": problems,
                          "located": a["latitude"] is not None and a["longitude"] is not None})

    def minutes_over(end_at: datetime) -> int:
        return int((now - end_at).total_seconds() // 60)

    return {
        "checked_at": now.replace(tzinfo=timezone.utc),
        "range": {"from": start.isoformat(), "to": end.isoformat()},
        "currency": "BDT",
        "alerts": {
            "full_areas": [a for a in out_areas if a["status"] == "full"],
            "almost_full_areas": [a for a in out_areas if a["status"] == "almost_full"],
            "overstays": [{"session_id": o["session_id"], "vehicle_plate": o["vehicle_plate"],
                           "slot_code": o["slot_code"], "area": o["area"], "driver_name": o["driver_name"],
                           "booking_end": o["booking_end"].replace(tzinfo=timezone.utc),
                           "entry_at": o["entry_at"].replace(tzinfo=timezone.utc),
                           "minutes_over": minutes_over(o["booking_end"])} for o in overstays],
            "maintenance": [{"slot_id": s["id"], "code": s["code"], "area": s["area"], "floor": s["floor"],
                             "type": s["slot_type"],
                             "since": s["updated_at"].replace(tzinfo=timezone.utc) if s["updated_at"] else None}
                            for s in slots if s["status"] == SlotStatus.MAINTENANCE.value],
        },
        "areas": sorted(out_areas, key=lambda a: a["name"].lower()),
    }


@analytics_router.post("/areas/{area_id}/locate")
def locate_area(area_id: int, host: CurrentHost) -> dict:
    """Look an area up on OpenStreetMap again (the host's "Locate" button)."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id, name FROM parking_areas WHERE id = %s", (area_id,))
        area = cursor.fetchone()
        if area is None:
            raise HTTPException(status_code=404, detail="Area not found.")
        listed = known_place(area["name"])
        try:
            # A manual retry skips a cached "not found".
            key = f"search:{normalize_place(area['name'] + ', Dhaka')}"
            cursor.execute("DELETE FROM geocode_cache WHERE cache_key = %s AND found = 0", (key,))
            db.commit()
            hit = geocode_search(f"{area['name']}, Dhaka", (listed[1], listed[2]) if listed else None,
                                 LIST_MATCH_KM if listed else DHAKA_RADIUS_KM)
        except GeocodingUnavailable:
            raise HTTPException(status_code=503, detail=(
                "OpenStreetMap could not be reached. Check the internet connection and try again."))
        if not hit:
            raise HTTPException(status_code=404, detail=(
                f'OpenStreetMap has no place called "{area["name"]}" in Dhaka. '
                "Rename the area to a known place name (e.g. Dhanmondi) to show it on the map."))
        cursor.execute("""UPDATE parking_areas SET latitude = %s, longitude = %s,
                          location_source = 'osm', location_label = %s WHERE id = %s""",
                       (hit["latitude"], hit["longitude"], hit["label"], area_id))
        sync_slot_positions(cursor, area_id)
        db.commit()
        return {"id": area_id, "name": area["name"], **hit, "location_source": "osm"}
    finally:
        cursor.close()
        db.close()


@assign_router.get("/where")
def where_am_i(user: CurrentDriver,
               latitude: float = Query(..., ge=-90, le=90),
               longitude: float = Query(..., ge=-180, le=180)) -> dict:
    """Name of the place at the driver's position (GPS or a spot clicked on
    the map), used to fill in "Preferred location": the nearest area centre,
    with OpenStreetMap's local name (reverse geocoding) as a detail."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT name, latitude, longitude FROM parking_areas
                          WHERE is_active = 1 AND latitude IS NOT NULL AND longitude IS NOT NULL""")
        saved = [(r["name"], float(r["latitude"]), float(r["longitude"])) for r in cursor.fetchall()]
        db.commit()
    finally:
        cursor.close()
        db.close()
    places = [(n, lat, lng) for n, (lat, lng) in DHAKA_PLACES.items()] + saved
    try:
        details = reverse_details(latitude, longitude)
    except GeocodingUnavailable:
        details = None
    named = name_position(latitude, longitude, places, (details or {}).get("address"))
    return {"latitude": round(latitude, 5), "longitude": round(longitude, 5), **named}

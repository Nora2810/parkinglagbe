"""Humaira Fairuj (23201567) · Member 2: Module 1 F2.

Module 1 F2 - Parking Slot Administration & Type Restrictions (host panel)
    GET    /api/v1/host/slots              list + filters + summary + options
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

Member 2's code is split into one file per feature:
    member_2.py             Module 1 F2  parking slot administration (this file)
    member_2_places.py      Dhaka place list + OpenStreetMap look-ups, shared by the files below
    member_2_assign.py      Module 2 F2  auto-assignment of the nearest slot
    member_2_vouchers.py    discount voucher management
    member_2_analytics.py   host analytics dashboard and parking alerts
"""

from __future__ import annotations

import logging
import re
import threading
import time as clock
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.database import get_db, utcnow
from backend.app.members.common_auth import CurrentHost
from backend.app.members.member_3 import SlotStatus, SlotType, _floor_sort_key
from backend.app.members.member_2_places import (
    DHAKA_PLACES, DHAKA_RADIUS_KM, geocode_search, GEOCODING_ON, GeocodingUnavailable,
    haversine_km, known_place, LIST_MATCH_KM, locate_place, NEARBY_KM, normalize_place,
    place_fields, reverse_details, search_places,
)


logger = logging.getLogger(__name__)

host_router = APIRouter(prefix="/api/v1/host/slots", tags=["host slots"])

FLOOR_RE = re.compile(r"^[A-Za-z0-9-]{1,10}$")
DUPLICATE_KEY = 1062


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

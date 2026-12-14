"""Humaira Fairuj (23201567) · Member 2: Module 2 F2.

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
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator

from backend.app.database import assign_booking_owner, get_db, utcnow
from backend.app.members.common_auth import CurrentDriver
from backend.app.members.member_3 import (
    SlotType, find_booking_conflict, lock_bookable_slot, normalize_datetime,
    validate_booking_window,
)
from backend.app.members.member_2 import (
    address_label, match_areas, rank_candidates, slot_takes, TAKES_TYPE_SQL, within_reach,
)
from backend.app.members.member_2_places import (
    areas_near, DHAKA_PLACES, GeocodingUnavailable, name_position, NEARBY_KM,
    normalize_place, reverse_details,
)
from backend.app.members.member_2_vouchers import slot_discounts


assign_router = APIRouter(prefix="/api/v1/auto-assign", tags=["auto-assign"])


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

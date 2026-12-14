"""Abrar Zaheen (22301170): availability and booking conflict features."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from enum import Enum

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from backend.app.database import (assign_booking_owner, cancel_user_booking, delete_booking_preset,
                                  get_db, get_booking_preset,
                                  list_slot_bookings_in_window, list_user_bookings,
                                  list_booking_presets, save_booking_preset,
                                  user_owns_booking, utcnow)
from backend.app.members.common_auth import CurrentDriver

router = APIRouter(prefix="/api/v1")


class SlotType(str, Enum):
    CAR = "Car"
    BIKE = "Bike"
    ELECTRIC = "Electric"
    HANDICAP = "Handicap"

    @property
    def short_code(self) -> str:
        return {self.CAR: "CAR", self.BIKE: "BIKE", self.ELECTRIC: "EV", self.HANDICAP: "HC"}[self]


# Added by Member 2 (Humaira): a slot can take several vehicle types (slots.vehicle_types,
# e.g. "Bike,Car"; slots.slot_type is its main type). Matches a slot (alias s) that
# takes the vehicle type passed twice as parameters. Same as member_2.TAKES_TYPE_SQL.
MULTI_TYPE_SQL = "(s.slot_type = %s OR FIND_IN_SET(%s, s.vehicle_types) > 0)"


class SlotStatus(str, Enum):
    ACTIVE = "active"
    MAINTENANCE = "maintenance"


class AvailabilityState(str, Enum):
    VACANT = "vacant"
    OCCUPIED = "occupied"
    RESERVED = "reserved"
    MAINTENANCE = "maintenance"


class FilterOptions(BaseModel):
    floors: list[str]
    types: list[SlotType]


class SlotAvailability(BaseModel):
    id: int
    code: str
    area_id: int
    floor: str
    type: SlotType
    type_code: str
    state: AvailabilityState


class AreaAvailability(BaseModel):
    id: int
    name: str
    address: str | None
    latitude: float | None = None
    longitude: float | None = None
    bookable: int
    vacant: int
    occupied: int
    reserved: int
    maintenance: int
    occupancy_percent: int


class DashboardSummary(BaseModel):
    bookable: int
    vacant: int
    occupied: int
    reserved: int
    maintenance: int
    area_count: int


class DashboardResponse(BaseModel):
    summary: DashboardSummary
    areas: list[AreaAvailability]
    slots: list[SlotAvailability]
    options: FilterOptions


class BookingRequest(BaseModel):
    slot_id: int = Field(gt=0)
    vehicle_plate: str = Field(min_length=2, max_length=30)
    start_at: datetime
    end_at: datetime


class BookingTimeUpdate(BaseModel):
    start_at: datetime
    end_at: datetime
    slot_id: int | None = Field(default=None, gt=0)


class BookingResponse(BaseModel):
    id: int
    user_id: int
    slot_id: int
    slot_code: str
    vehicle_plate: str
    start_at: datetime
    end_at: datetime
    status: str


class BookingPresetIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    vehicle_id: int = Field(gt=0)
    area_id: int = Field(gt=0)
    start_time: time
    end_time: time


def _validate_preset(cursor, payload: BookingPresetIn, user_id: int,
                     preset_id: int | None = None) -> tuple[str, int, int]:
    name = " ".join(payload.name.split())
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Preset name must contain at least 2 characters.")
    if payload.start_time == payload.end_time:
        raise HTTPException(status_code=422, detail="Start and end times must be different.")
    cursor.execute("SELECT id FROM vehicles WHERE id = %s AND user_id = %s AND approval_status = 'approved'",
                   (payload.vehicle_id, user_id))
    if cursor.fetchone() is None:
        raise HTTPException(status_code=422, detail="Choose one of your approved vehicles.")
    cursor.execute("SELECT id FROM parking_areas WHERE id = %s AND is_active = 1", (payload.area_id,))
    if cursor.fetchone() is None:
        raise HTTPException(status_code=422, detail="Choose an active parking area.")
    cursor.execute("SELECT id FROM booking_presets WHERE user_id = %s AND LOWER(name) = LOWER(%s)",
                   (user_id, name))
    existing = cursor.fetchone()
    if existing and int(existing[0] if not isinstance(existing, dict) else existing["id"]) != preset_id:
        raise HTTPException(status_code=409, detail="A preset with this name already exists.")
    return name, payload.vehicle_id, payload.area_id


@router.get("/booking-presets", tags=["booking presets"])
def booking_presets(user: CurrentDriver) -> dict:
    db = get_db()
    try:
        return {"presets": list_booking_presets(db, user["id"])}
    finally:
        db.close()


@router.post("/booking-presets", status_code=201, tags=["booking presets"])
def create_booking_preset(payload: BookingPresetIn, user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor()
    try:
        name, vehicle_id, area_id = _validate_preset(cursor, payload, user["id"])
        preset_id = save_booking_preset(db, user["id"], name, vehicle_id, area_id,
                                        payload.start_time, payload.end_time, utcnow())
        db.commit()
        return {"preset": get_booking_preset(db, preset_id, user["id"])}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@router.put("/booking-presets/{preset_id}", tags=["booking presets"])
def update_booking_preset(preset_id: int, payload: BookingPresetIn,
                          user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor()
    try:
        if get_booking_preset(db, preset_id, user["id"]) is None:
            raise HTTPException(status_code=404, detail="Booking preset not found.")
        name, vehicle_id, area_id = _validate_preset(cursor, payload, user["id"], preset_id)
        save_booking_preset(db, user["id"], name, vehicle_id, area_id,
                            payload.start_time, payload.end_time, utcnow(), preset_id)
        db.commit()
        return {"preset": get_booking_preset(db, preset_id, user["id"])}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@router.delete("/booking-presets/{preset_id}", status_code=204, tags=["booking presets"])
def remove_booking_preset(preset_id: int, user: CurrentDriver) -> Response:
    db = get_db()
    try:
        if not delete_booking_preset(db, preset_id, user["id"]):
            raise HTTPException(status_code=404, detail="Booking preset not found.")
        db.commit()
        return Response(status_code=204)
    finally:
        db.close()


@dataclass(frozen=True)
class AvailabilityFilters:
    floor: str | None = None
    slot_type: SlotType | None = None
    area_id: int | None = None


def _floor_sort_key(floor: str) -> tuple[int, int | str]:
    value = floor.strip().upper()
    if value == "G":
        return (0, 0)
    if value.isdigit():
        return (1, int(value))
    return (2, value)


def _cursor_rows(cursor, sql: str, params: tuple = ()) -> list[dict]:
    cursor.execute(sql, params)
    return list(cursor.fetchall())


def build_dashboard(db, filters: AvailabilityFilters | None = None,
                    now: datetime | None = None) -> DashboardResponse:
    """Return filtered area counts and per-slot availability states."""
    filters = filters or AvailabilityFilters()
    now = now or utcnow()
    where = ["a.is_active = 1"]
    params: list[object] = []
    if filters.floor:
        where.append("LOWER(s.floor) = LOWER(%s)")
        params.append(filters.floor)
    if filters.slot_type:
        # Changed by Member 2 (Humaira): a slot can take several vehicle types,
        # so this finds every slot that takes the chosen type.
        where.append(MULTI_TYPE_SQL)
        params.extend([filters.slot_type.value, filters.slot_type.value])
    if filters.area_id:
        where.append("s.area_id = %s")
        params.append(filters.area_id)

    cursor = db.cursor(dictionary=True)
    try:
        rows = _cursor_rows(cursor, f"""
            SELECT s.id, s.code, s.area_id, s.floor, s.slot_type, s.status AS slot_status,
                   a.name AS area_name, a.address, a.latitude, a.longitude
            FROM slots s JOIN parking_areas a ON a.id = s.area_id
            WHERE {' AND '.join(where)}
            ORDER BY a.name, s.floor, s.code
        """, tuple(params))
        occupied_rows = _cursor_rows(cursor, """
            SELECT slot_id FROM parking_sessions
            WHERE exit_at IS NULL AND status = 'active'
            UNION
            SELECT slot_id FROM bookings
            WHERE status IN ('pending', 'confirmed') AND start_at <= %s AND end_at > %s
        """, (now, now))
        occupied_ids = {int(row["slot_id"]) for row in occupied_rows}
        reserved_rows = _cursor_rows(cursor, """
            SELECT DISTINCT slot_id FROM bookings
            WHERE status IN ('pending', 'confirmed') AND start_at > %s AND end_at > %s
        """, (now, now))
        reserved_ids = {int(row["slot_id"]) for row in reserved_rows}
        option_rows = _cursor_rows(cursor, """
            SELECT DISTINCT s.floor, s.slot_type FROM slots s
            JOIN parking_areas a ON a.id = s.area_id WHERE a.is_active = 1
        """)
    finally:
        cursor.close()

    area_info: dict[int, dict] = {}
    counts: dict[int, dict[str, int]] = {}
    slots: list[SlotAvailability] = []
    for row in rows:
        area_id = int(row["area_id"])
        area_info[area_id] = row
        count = counts.setdefault(area_id, {
            "bookable": 0, "vacant": 0, "occupied": 0, "reserved": 0, "maintenance": 0,
        })
        if row["slot_status"] == SlotStatus.MAINTENANCE.value:
            state = AvailabilityState.MAINTENANCE
            count["maintenance"] += 1
        elif int(row["id"]) in occupied_ids:
            state = AvailabilityState.OCCUPIED
            count["bookable"] += 1
            count["occupied"] += 1
        elif int(row["id"]) in reserved_ids:
            state = AvailabilityState.RESERVED
            count["bookable"] += 1
            count["vacant"] += 1  # still unoccupied now; the reservation is shown separately
            count["reserved"] += 1
        else:
            state = AvailabilityState.VACANT
            count["bookable"] += 1
            count["vacant"] += 1

        slot_type = SlotType(row["slot_type"])
        slots.append(SlotAvailability(
            id=int(row["id"]), code=row["code"], area_id=area_id, floor=row["floor"],
            type=slot_type, type_code=slot_type.short_code, state=state,
        ))

    areas = []
    for area_id, count in sorted(counts.items()):
        row = area_info[area_id]
        bookable = count["bookable"]
        areas.append(AreaAvailability(
            id=area_id, name=row["area_name"], address=row["address"],
            latitude=row["latitude"], longitude=row["longitude"], **count,
            occupancy_percent=round(count["occupied"] / bookable * 100) if bookable else 0,
        ))

    return DashboardResponse(
        summary=DashboardSummary(
            bookable=sum(area.bookable for area in areas),
            vacant=sum(area.vacant for area in areas),
            occupied=sum(area.occupied for area in areas),
            reserved=sum(area.reserved for area in areas),
            maintenance=sum(area.maintenance for area in areas),
            area_count=len(areas),
        ),
        areas=areas,
        slots=slots,
        options=FilterOptions(
            floors=sorted({row["floor"] for row in option_rows}, key=_floor_sort_key),
            types=sorted({SlotType(row["slot_type"]) for row in option_rows}, key=lambda item: item.value),
        ),
    )


def normalize_datetime(value: datetime) -> datetime:
    """Store request timestamps as naive UTC values for MySQL DATETIME."""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def validate_booking_window(start_at: datetime, end_at: datetime) -> None:
    if start_at <= utcnow():
        raise HTTPException(status_code=422, detail="Booking start time must be in the future.")
    if end_at <= start_at:
        raise HTTPException(status_code=422, detail="Booking end time must be after its start time.")


def lock_bookable_slot(cursor, slot_id: int) -> dict | None:
    """Lock the slot row while validating and saving its booking."""
    # vehicle_types added by Member 2 (Humaira): every vehicle type the slot takes.
    cursor.execute("""
        SELECT s.id, s.code, s.area_id, s.slot_type, s.vehicle_types
        FROM slots s JOIN parking_areas a ON a.id = s.area_id
        WHERE s.id = %s AND s.status = 'active' AND a.is_active = 1
        FOR UPDATE
    """, (slot_id,))
    return cursor.fetchone()


def find_booking_conflict(cursor, slot_id: int, start_at: datetime, end_at: datetime,
                          exclude_booking_id: int | None = None) -> bool:
    """Half-open intervals allow one booking to start when another ends."""
    sql = """
        SELECT id FROM bookings
        WHERE slot_id = %s
          AND status IN ('pending', 'confirmed')
          AND start_at < %s AND end_at > %s
    """
    params: list[object] = [slot_id, end_at, start_at]
    if exclude_booking_id is not None:
        sql += " AND id <> %s"
        params.append(exclude_booking_id)
    cursor.execute(sql + " LIMIT 1", tuple(params))
    return cursor.fetchone() is not None


def find_alternative_slots(cursor, slot: dict, start_at: datetime,
                           end_at: datetime, vehicle_type: str | None = None) -> list[dict]:
    """Find same-type free slots for the requested window; prefer its area.
    Changed by Member 2 (Humaira): with vehicle_type, any free slot that takes
    that vehicle type (a slot can take several types)."""
    wanted = vehicle_type or slot["slot_type"]
    cursor.execute("""
        SELECT s.id, s.code, s.floor, a.name AS area_name
        FROM slots s JOIN parking_areas a ON a.id = s.area_id
        WHERE """ + MULTI_TYPE_SQL + """ AND s.id <> %s
          AND s.status = 'active' AND a.is_active = 1
          AND NOT EXISTS (
              SELECT 1 FROM bookings b
              WHERE b.slot_id = s.id
                AND b.status IN ('pending', 'confirmed')
                AND b.start_at < %s AND b.end_at > %s
          )
          AND NOT EXISTS (
              SELECT 1 FROM parking_sessions p
              WHERE p.slot_id = s.id AND p.entry_at < %s
                AND (p.exit_at IS NULL OR p.exit_at > %s)
          )
        ORDER BY (s.area_id = %s) DESC, a.name, s.floor, s.code
    """, (wanted, wanted, slot["id"], end_at, start_at,
          end_at, start_at, slot["area_id"]))
    return list(cursor.fetchall())


def booking_conflict_error(cursor, slot: dict, start_at: datetime,
                           end_at: datetime, vehicle_type: str | None = None) -> HTTPException:
    cursor.execute("""
        SELECT start_at, end_at FROM bookings
        WHERE slot_id = %s
          AND status IN ('pending', 'confirmed')
          AND start_at < %s AND end_at > %s
        ORDER BY start_at
        LIMIT 1
    """, (slot["id"], end_at, start_at))
    conflict = cursor.fetchone()
    if conflict:
        # MySQL DATETIME values are naive UTC in this project. Preserve that
        # timezone in the API response so browsers plot the booked window at
        # the correct local time beside the ISO timestamps from the request.
        conflict = {
            key: value.replace(tzinfo=timezone.utc).isoformat()
            for key, value in conflict.items()
        }
    return HTTPException(status_code=409, detail={
        "message": "This slot is already booked for part or all of that time window.",
        "conflict": conflict,
        "alternatives": find_alternative_slots(cursor, slot, start_at, end_at, vehicle_type),
    })


@router.get("/availability/dashboard", response_model=DashboardResponse,
            tags=["availability"])
def dashboard(user: CurrentDriver,
              floor: str | None = None,
              slot_type: SlotType | None = Query(None, alias="type"),
              area_id: int | None = Query(None, ge=1)):
    db = get_db()
    try:
        return build_dashboard(db, AvailabilityFilters(floor, slot_type, area_id))
    finally:
        db.close()


@router.get("/bookings/mine", tags=["bookings"])
def my_bookings(user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor()
    try:
        from backend.app.members.member_1 import expire_unpaid_prebookings
        expire_unpaid_prebookings(cursor)
        db.commit()
        return {"bookings": list_user_bookings(db, user["id"])}
    finally:
        cursor.close()
        db.close()


@router.get("/bookings/{booking_id}/alternatives", tags=["bookings"])
def booking_slot_alternatives(booking_id: int, user: CurrentDriver,
                              start_at: datetime, end_at: datetime) -> dict:
    """List same-type active slots available for a pending booking's edited window."""
    start_at = normalize_datetime(start_at)
    end_at = normalize_datetime(end_at)
    validate_booking_window(start_at, end_at)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT b.status, b.start_at, s.id, s.code, s.floor, s.slot_type, s.status AS slot_status,
                   s.area_id, a.name AS area_name, a.is_active AS area_active
            FROM bookings b JOIN slots s ON s.id = b.slot_id
            JOIN parking_areas a ON a.id = s.area_id
            WHERE b.id = %s
        """, (booking_id,))
        row = cursor.fetchone()
        if row is None or not user_owns_booking(db, booking_id, user["id"]):
            raise HTTPException(status_code=404, detail="Booking not found.")
        if row["status"] != "pending" or row["start_at"] <= utcnow():
            raise HTTPException(status_code=409, detail="Only upcoming pending bookings can be changed.")
        current_available = (row["slot_status"] == "active" and row["area_active"]
                             and not find_booking_conflict(
                                 cursor, row["id"], start_at, end_at, booking_id))
        if current_available:
            cursor.execute("""
                SELECT 1 FROM parking_sessions
                WHERE slot_id=%s AND entry_at < %s
                  AND (exit_at IS NULL OR exit_at > %s)
                LIMIT 1
            """, (row["id"], end_at, start_at))
            current_available = cursor.fetchone() is None
        current_slot = ({
            "id": row["id"], "code": row["code"], "floor": row["floor"],
            "area_name": row["area_name"], "is_current": True,
        } if current_available else None)
        alternatives = find_alternative_slots(cursor, row, start_at, end_at)
        return {"current_slot": current_slot, "alternatives": alternatives}
    finally:
        cursor.close()
        db.close()


@router.get("/slots/{slot_id}/timeline", tags=["availability"])
def slot_timeline(slot_id: int, user: CurrentDriver, start_at: datetime,
                  end_at: datetime, exclude_booking_id: int | None = None) -> dict:
    """Return other bookings overlapping the requested visible timeline."""
    start_at = normalize_datetime(start_at)
    end_at = normalize_datetime(end_at)
    if end_at <= start_at:
        raise HTTPException(status_code=422, detail="Timeline end must follow its start.")
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("SELECT 1 FROM slots WHERE id=%s", (slot_id,))
        if cursor.fetchone() is None:
            raise HTTPException(status_code=404, detail="Parking slot not found.")
        bookings = list_slot_bookings_in_window(
            db, slot_id, start_at, end_at, exclude_booking_id)
        return {"bookings": [{
            "id": row["id"],
            "start_at": row["start_at"].replace(tzinfo=timezone.utc).isoformat(),
            "end_at": row["end_at"].replace(tzinfo=timezone.utc).isoformat(),
        } for row in bookings]}
    finally:
        cursor.close()
        db.close()


@router.post("/bookings", response_model=BookingResponse, status_code=201,
             tags=["bookings"])
def create_booking(request: BookingRequest, user: CurrentDriver) -> BookingResponse:
    start_at = normalize_datetime(request.start_at)
    end_at = normalize_datetime(request.end_at)
    plate = request.vehicle_plate.strip().upper()
    if len(plate) < 2:
        raise HTTPException(status_code=422, detail="Vehicle plate is required.")
    validate_booking_window(start_at, end_at)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        slot = lock_bookable_slot(cursor, request.slot_id)
        if slot is None:
            raise HTTPException(status_code=404, detail="Active parking slot not found.")
        plate_key = "".join(character for character in plate if character.isalnum())
        cursor.execute("""SELECT vehicle_type FROM vehicles
                          WHERE user_id=%s AND plate_key=%s""", (user["id"], plate_key))
        vehicle = cursor.fetchone()
        if vehicle is None:
            raise HTTPException(status_code=422,
                                detail="Choose a vehicle registered to your account before booking.")
        # Changed by Member 2 (Humaira): a slot can take several vehicle types.
        from backend.app.members.member_2 import slot_takes, slot_types_text
        if not slot_takes(slot, vehicle["vehicle_type"]):
            raise HTTPException(
                status_code=422,
                detail=(f"This is a {slot_types_text(slot)} slot, but the selected vehicle is "
                        f"{vehicle['vehicle_type']}. Choose a matching vehicle or slot."),
            )
        if find_booking_conflict(cursor, slot["id"], start_at, end_at):
            raise booking_conflict_error(cursor, slot, start_at, end_at, vehicle["vehicle_type"])

        now = utcnow()
        cursor.execute("""
            INSERT INTO bookings
                (slot_id, vehicle_plate, start_at, end_at, status, created_at, updated_at)
            VALUES (%s, %s, %s, %s, 'pending', %s, %s)
        """, (slot["id"], plate, start_at, end_at, now, now))
        booking_id = cursor.lastrowid
        assign_booking_owner(db, booking_id, user["id"])
        db.commit()
        return BookingResponse(
            id=booking_id, user_id=user["id"], slot_id=slot["id"], slot_code=slot["code"],
            vehicle_plate=plate, start_at=start_at, end_at=end_at, status="pending",
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@router.put("/bookings/{booking_id}", response_model=BookingResponse,
            tags=["bookings"])
def update_booking(booking_id: int, request: BookingTimeUpdate, user: CurrentDriver) -> BookingResponse:
    start_at = normalize_datetime(request.start_at)
    end_at = normalize_datetime(request.end_at)
    validate_booking_window(start_at, end_at)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT id, slot_id, vehicle_plate, start_at, end_at, status
            FROM bookings WHERE id = %s FOR UPDATE
        """, (booking_id,))
        booking = cursor.fetchone()
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if not user_owns_booking(db, booking_id, user["id"]):
            raise HTTPException(status_code=404, detail="Booking not found.")
        if booking["status"] != "pending":
            raise HTTPException(status_code=409, detail="Only pending bookings can be changed.")
        if booking["start_at"] <= utcnow():
            raise HTTPException(status_code=409, detail="A booking cannot be changed after it has started.")

        slot = lock_bookable_slot(cursor, request.slot_id or booking["slot_id"])
        if slot is None:
            raise HTTPException(status_code=409, detail="This slot is inactive or in maintenance.")
        # Changed by Member 2 (Humaira): a slot can take several vehicle types, so the
        # new slot must take the booked vehicle's type (else the old slot's main type).
        from backend.app.members.member_2 import slot_takes
        cursor.execute("SELECT slot_type FROM slots WHERE id=%s", (booking["slot_id"],))
        original_slot_type = cursor.fetchone()["slot_type"]
        cursor.execute("""SELECT vehicle_type FROM vehicles WHERE user_id = %s AND plate_key = %s""",
                       (user["id"], "".join(ch for ch in booking["vehicle_plate"].upper() if ch.isalnum())))
        booked = cursor.fetchone()
        vehicle_type = booked["vehicle_type"] if booked else original_slot_type
        if not slot_takes(slot, vehicle_type):
            raise HTTPException(status_code=422, detail="Choose a slot that matches this vehicle type.")
        if find_booking_conflict(cursor, slot["id"], start_at, end_at, booking_id):
            raise booking_conflict_error(cursor, slot, start_at, end_at, vehicle_type)

        cursor.execute("""
            UPDATE bookings SET slot_id = %s, start_at = %s, end_at = %s, updated_at = %s
            WHERE id = %s
        """, (slot["id"], start_at, end_at, utcnow(), booking_id))
        if slot["id"] != booking["slot_id"]:
            # Member 2's part: a discount voucher only works on its own host's slots,
            # so it is taken off if the booking moves to another host's slot.
            from backend.app.members.member_2_vouchers import booking_slot_changed  # Changed by Member 2 (Humaira): moved to member_2_vouchers.py
            booking_slot_changed(cursor, booking_id, slot["id"])
        db.commit()
        return BookingResponse(
            id=booking_id, user_id=user["id"], slot_id=slot["id"], slot_code=slot["code"],
            vehicle_plate=booking["vehicle_plate"], start_at=start_at,
            end_at=end_at, status=booking["status"],
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@router.delete("/bookings/{booking_id}", tags=["bookings"])
def cancel_booking(booking_id: int, user: CurrentDriver) -> dict:
    db = get_db()
    try:
        result = cancel_user_booking(db, booking_id, user["id"], utcnow())
        if result == "not_found":
            raise HTTPException(status_code=404, detail="Booking not found.")
        if result == "not_cancellable":
            raise HTTPException(status_code=409,
                                detail="Only pending or confirmed bookings can be cancelled.")
        if result == "already_started":
            raise HTTPException(status_code=409,
                                detail="A booking cannot be cancelled after it has started.")
        db.commit()
        return {"id": booking_id, "status": "cancelled"}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

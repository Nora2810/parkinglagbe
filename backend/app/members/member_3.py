"""Abrar Zaheen (22301170): availability dashboard and booking conflicts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.app.database import (
    alternative_slots,
    booking_for_update,
    booking_rate,
    dashboard_snapshot,
    get_db,
    has_booking_or_session_conflict,
    insert_booking,
    lock_active_slot,
    update_booking_window,
    utcnow,
    vehicle_by_plate,
)

router = APIRouter(prefix="/api/v1")


class SlotType(str, Enum):
    STANDARD = "standard"
    ELECTRIC = "electric"
    HANDICAP = "handicap"


class SlotState(str, Enum):
    VACANT = "vacant"
    OCCUPIED = "occupied"
    MAINTENANCE = "maintenance"


class DashboardResponse(BaseModel):
    summary: dict
    areas: list[dict]
    slots: list[dict]
    options: dict


class BookingRequest(BaseModel):
    slot_id: int = Field(gt=0)
    vehicle_plate: str = Field(min_length=2, max_length=30)
    start_at: datetime
    end_at: datetime


class BookingTimeUpdate(BaseModel):
    start_at: datetime
    end_at: datetime


class BookingResponse(BaseModel):
    id: int
    slot_id: int
    slot_code: str
    vehicle_plate: str
    start_at: datetime
    end_at: datetime
    status: str


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _validate_window(start_at: datetime, end_at: datetime) -> None:
    if start_at <= utcnow():
        raise HTTPException(422, "Booking start time must be in the future.")
    if end_at <= start_at:
        raise HTTPException(422, "Booking end time must be after its start time.")


@router.get("/availability/dashboard", response_model=DashboardResponse, tags=["availability"])
def dashboard(
    floor: str | None = None,
    slot_type: SlotType | None = Query(None, alias="type"),
    area: str | None = Query(None, alias="area_id"),
):
    """Return live slot counts, optionally filtered by floor, type, or area."""
    slots, occupied, options = dashboard_snapshot(
        floor, slot_type.value if slot_type else None, area, utcnow()
    )

    area_counts: dict[str, dict[str, object]] = {}
    slot_results = []
    for slot in slots:
        area_name = slot["area"]
        counts = area_counts.setdefault(area_name, {
            "bookable": 0, "vacant": 0, "occupied": 0, "maintenance": 0,
            "address": slot["building_name"] or slot["road_no"],
        })
        if slot["status"] == "maintenance":
            state = SlotState.MAINTENANCE
            counts["maintenance"] += 1
        elif int(slot["id"]) in occupied:
            state = SlotState.OCCUPIED
            counts["bookable"] += 1
            counts["occupied"] += 1
        else:
            state = SlotState.VACANT
            counts["bookable"] += 1
            counts["vacant"] += 1
        slot_results.append({
            "id": int(slot["id"]), "code": slot["code"], "area": area_name,
            "area_id": area_name, "floor": slot["floor"], "type": slot["type"],
            "type_code": {"standard": "STD", "electric": "EV", "handicap": "HC"}.get(slot["type"], slot["type"]),
            "state": state.value,
        })

    area_results = []
    for name, counts in sorted(area_counts.items()):
        bookable = counts["bookable"]
        area_results.append({
            "id": name, "name": name, "address": counts["address"], **counts,
            "occupancy_percent": round(counts["occupied"] * 100 / bookable) if bookable else 0,
        })

    return DashboardResponse(
        summary={
            "bookable": sum(a["bookable"] for a in area_results),
            "vacant": sum(a["vacant"] for a in area_results),
            "occupied": sum(a["occupied"] for a in area_results),
            "maintenance": sum(a["maintenance"] for a in area_results),
            "area_count": len(area_results),
        },
        areas=area_results,
        slots=slot_results,
        options={
            "floors": sorted({str(row["floor"]) for row in options}),
            "types": sorted({str(row["slot_type"]) for row in options}),
        },
    )


def _conflict(cursor, slot: dict, start_at: datetime, end_at: datetime) -> HTTPException:
    return HTTPException(409, detail={
        "message": "This slot is already booked for part or all of that time window.",
        "alternatives": alternative_slots(cursor, slot, start_at, end_at),
    })


@router.post("/bookings", response_model=BookingResponse, status_code=201, tags=["bookings"])
def create_booking(request: BookingRequest) -> BookingResponse:
    start_at, end_at = _naive_utc(request.start_at), _naive_utc(request.end_at)
    _validate_window(start_at, end_at)
    plate = request.vehicle_plate.strip().upper()
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        slot = lock_active_slot(cursor, request.slot_id)
        if slot is None:
            raise HTTPException(404, "Active parking slot not found.")
        vehicle = vehicle_by_plate(cursor, plate)
        if vehicle is None:
            raise HTTPException(404, "Registered vehicle not found.")
        if has_booking_or_session_conflict(cursor, slot["id"], start_at, end_at):
            raise _conflict(cursor, slot, start_at, end_at)
        rate = booking_rate(cursor, vehicle["id"], slot["slot_type"])
        if rate is None:
            raise HTTPException(422, "No hourly rate is configured for this vehicle and slot type.")
        user_id, hourly_rate = rate
        duration = (end_at - start_at).total_seconds() / 3600
        fee = round(duration * hourly_rate, 2)
        now = utcnow()
        booking_id = insert_booking(
            cursor, user_id, vehicle["id"], slot["id"], start_at, end_at,
            hourly_rate, duration, fee, now,
        )
        db.commit()
        return BookingResponse(
            id=booking_id, slot_id=int(slot["id"]), slot_code=slot["slot_code"],
            vehicle_plate=plate, start_at=start_at, end_at=end_at, status="pending",
        )
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@router.put("/bookings/{booking_id}", response_model=BookingResponse, tags=["bookings"])
def update_booking(booking_id: int, request: BookingTimeUpdate) -> BookingResponse:
    start_at, end_at = _naive_utc(request.start_at), _naive_utc(request.end_at)
    _validate_window(start_at, end_at)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        booking = booking_for_update(cursor, booking_id)
        if booking is None:
            raise HTTPException(404, "Booking not found.")
        if booking["status"] not in ("pending", "confirmed"):
            raise HTTPException(409, "Only pending or confirmed bookings can be changed.")
        if booking["start_time"] <= utcnow():
            raise HTTPException(409, "A booking cannot be changed after it has started.")
        slot = lock_active_slot(cursor, int(booking["slot_id"]))
        if slot is None:
            raise HTTPException(409, "This booking's slot is inactive or in maintenance.")
        if has_booking_or_session_conflict(cursor, slot["id"], start_at, end_at, booking_id):
            raise _conflict(cursor, slot, start_at, end_at)
        rate = booking_rate(cursor, int(booking["vehicle_id"]), booking["slot_type"])
        if rate is None:
            raise HTTPException(422, "No hourly rate is configured for this vehicle and slot type.")
        _, hourly_rate = rate
        duration = (end_at - start_at).total_seconds() / 3600
        fee = round(duration * hourly_rate, 2)
        update_booking_window(cursor, booking_id, start_at, end_at, duration, hourly_rate, fee)
        db.commit()
        return BookingResponse(
            id=booking_id, slot_id=int(slot["id"]), slot_code=slot["slot_code"],
            vehicle_plate=booking["plate_number"], start_at=start_at,
            end_at=end_at, status=booking["status"],
        )
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()

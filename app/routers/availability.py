"""Live availability dashboard + booking creation (driver).

  GET  /api/v1/availability/dashboard   areas, per-slot state (vacant / occupied / maintenance), filters
  POST /api/v1/bookings                 book a slot (409 + conflict window + alternatives on overlap)
  GET  /api/v1/bookings/mine            the driver's bookings (short list shown on the availability page)
  PUT  /api/v1/bookings/{id}            change the time (same rules as My Bookings > Change time)
"""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.core.deps import CurrentDriver
from app.core.timeutil import local_iso, now_local, to_local_naive
from app.models import Booking, Slot, SlotStatus, SlotType
from app.services import booking_core as core
from app.services import booking_manage_service as manage

router = APIRouter(prefix="/api/v1", tags=["Availability & Booking"])


class BookingRequest(BaseModel):
    slot_id: int = Field(gt=0)
    vehicle_plate: str = Field(min_length=2, max_length=30)
    start_at: datetime
    end_at: datetime
    voucher_code: str | None = Field(default=None, max_length=30)


class BookingTimeUpdate(BaseModel):
    start_at: datetime
    end_at: datetime


def booking_json(b: Booking) -> dict:
    return {
        "id": b.id, "user_id": b.user_id, "slot_id": b.slot_id, "slot_code": b.slot.slot_code,
        "area_name": b.slot.area, "vehicle_plate": b.vehicle.plate_number,
        "start_at": local_iso(b.start_time), "end_at": local_iso(b.end_time),
        "status": b.status.value.lower(),
        "hourly_rate": b.hourly_rate, "duration_hours": b.duration_hours,
        "total_amount": b.total_amount, "discount_amount": b.discount_amount,
    }


def _floor_key(floor: str):
    v = floor.strip().upper()
    if v == "G":
        return (0, 0)
    return (1, int(v)) if v.isdigit() else (2, v)


@router.get("/availability/dashboard")
def dashboard(user: CurrentDriver, floor: str | None = None,
              slot_type: str | None = Query(None, alias="type"), area_id: int | None = Query(None, ge=1),
              db: Session = Depends(get_db)):
    now = now_local()
    areas = {a["name"].lower(): a for a in core.area_rows(db)}
    all_slots = db.scalars(select(Slot).order_by(Slot.area, Slot.floor, Slot.slot_code)).all()
    options = {
        "floors": sorted({s.floor for s in all_slots}, key=_floor_key),
        "types": sorted({s.slot_type.value for s in all_slots}),
    }
    slots = all_slots
    if floor:
        slots = [s for s in slots if s.floor.lower() == floor.lower()]
    if slot_type:
        slots = [s for s in slots if s.slot_type.value.lower() == slot_type.lower()]
    if area_id:
        name = core.area_name_for_id(db, area_id)
        slots = [s for s in slots if s.area == name]

    busy = core.busy_slot_ids(db, now, now + timedelta(seconds=1))   # "occupied right now"
    counts: dict[str, dict[str, int]] = {}
    out_slots = []
    for s in slots:
        c = counts.setdefault(s.area, {"bookable": 0, "vacant": 0, "occupied": 0, "maintenance": 0})
        if s.status == SlotStatus.maintenance:
            state = "maintenance"; c["maintenance"] += 1
        elif s.id in busy:
            state = "occupied"; c["bookable"] += 1; c["occupied"] += 1
        else:
            state = "vacant"; c["bookable"] += 1; c["vacant"] += 1
        out_slots.append({"id": s.id, "code": s.slot_code, "area_id": areas[s.area.lower()]["id"],
                          "floor": s.floor, "type": s.slot_type.value, "type_code": core.TYPE_CODE[s.slot_type],
                          "state": state})
    area_out = []
    for name, c in sorted(counts.items(), key=lambda kv: areas[kv[0].lower()]["id"]):
        a = areas[name.lower()]
        area_out.append({"id": a["id"], "name": a["name"], "address": a["address"], "latitude": a["latitude"],
                         "longitude": a["longitude"], **c,
                         "occupancy_percent": round(c["occupied"] / c["bookable"] * 100) if c["bookable"] else 0})
    return {
        "summary": {k: sum(a[k] for a in area_out) for k in ("bookable", "vacant", "occupied", "maintenance")}
                   | {"area_count": len(area_out)},
        "areas": area_out, "slots": out_slots, "options": options,
    }


@router.get("/bookings/mine")
def my_bookings(user: CurrentDriver, db: Session = Depends(get_db)):
    rows = db.scalars(select(Booking).options(joinedload(Booking.slot), joinedload(Booking.vehicle))
                      .where(Booking.user_id == user.id).order_by(Booking.start_time.desc())).all()
    return {"bookings": [booking_json(b) for b in rows]}


@router.post("/bookings", status_code=201)
def create_booking(body: BookingRequest, user: CurrentDriver, db: Session = Depends(get_db)):
    b = core.create_booking(db, user, body.slot_id, body.vehicle_plate,
                            to_local_naive(body.start_at), to_local_naive(body.end_at), body.voucher_code)
    return booking_json(b)


@router.put("/bookings/{booking_id}")
def update_booking(booking_id: int, body: BookingTimeUpdate, user: CurrentDriver, db: Session = Depends(get_db)):
    b = manage.get_owned_booking(db, booking_id, user.id)
    start, end = to_local_naive(body.start_at), to_local_naive(body.end_at)
    b = manage.modify_booking(db, b, start, end)
    return booking_json(b)

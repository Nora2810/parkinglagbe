"""Host panel: parking slot administration & type restrictions.

    GET    /api/v1/host/slots              list + filters + summary + options
    POST   /api/v1/host/slots              create (slot ID is auto-generated, e.g. D-101)
    GET    /api/v1/host/slots/{id}         one slot
    PUT    /api/v1/host/slots/{id}         edit (slot ID never changes)
    PATCH  /api/v1/host/slots/{id}/status  active <-> maintenance
    DELETE /api/v1/host/slots/{id}         delete (blocked if it has booking / parking history)

A slot in maintenance is excluded from booking and availability counts.
"""
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import CurrentHost
from app.core.timeutil import now_local
from app.models import Booking, BookingStatus, ParkingSession, Slot, SlotStatus, SlotType
from app.services import booking_core as core
from app.services.assign_helpers import address_label, clean_text, floor_sort_key, next_slot_code, slot_code_letter

router = APIRouter(prefix="/api/v1/host/slots", tags=["Host: Parking Slots"])

FLOOR_RE = re.compile(r"^[A-Za-z0-9-]{1,10}$")
HOST_TYPES = [SlotType.car, SlotType.bike, SlotType.electric, SlotType.handicap]


class SlotIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    area: str = Field(min_length=1, max_length=100)
    floor: str = Field(min_length=1, max_length=10)
    slot_type: SlotType = Field(alias="type")
    status: str = "active"
    road_no: str | None = Field(default=None, max_length=30)
    building_name: str | None = Field(default=None, max_length=100)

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

    @field_validator("status")
    @classmethod
    def _status(cls, value: str) -> str:
        if value.lower() not in ("active", "maintenance"):
            raise ValueError("Status must be active or maintenance.")
        return value.lower()


class StatusIn(BaseModel):
    status: str

    @field_validator("status")
    @classmethod
    def _status(cls, value: str) -> str:
        if value.lower() not in ("active", "maintenance"):
            raise ValueError("Status must be active or maintenance.")
        return value.lower()


def _status(value: str) -> SlotStatus:
    return SlotStatus.active if value == "active" else SlotStatus.maintenance


def _upcoming(db: Session) -> dict[int, int]:
    rows = db.execute(select(Booking.slot_id, func.count(Booking.id)).where(
        Booking.status != BookingStatus.cancelled, Booking.end_time > now_local()).group_by(Booking.slot_id)).all()
    return {sid: n for sid, n in rows}


def _out(db: Session, s: Slot, upcoming: dict[int, int] | None = None) -> dict:
    area_id = core.area_id_for_name(db, s.area)
    up = (upcoming if upcoming is not None else _upcoming(db)).get(s.id, 0)
    return {
        "id": s.id, "code": s.slot_code, "area_id": area_id, "area": s.area, "floor": s.floor,
        "type": s.slot_type.value, "type_code": core.TYPE_CODE[s.slot_type],
        "status": s.status.name, "road_no": s.road_no, "building_name": s.building_name,
        "address_label": address_label(s.area, s.road_no, s.building_name),
        "upcoming_bookings": up, "created_at": s.created_at, "updated_at": s.created_at,
    }


def _get(db: Session, slot_id: int) -> Slot:
    s = db.get(Slot, slot_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Slot not found.")
    return s


def _area_coords(db: Session, area: str) -> tuple[float | None, float | None]:
    row = db.execute(select(Slot.latitude, Slot.longitude).where(
        func.lower(Slot.area) == area.lower(), Slot.latitude.is_not(None))).first()
    return (row[0], row[1]) if row else (None, None)


@router.get("")
def list_slots(host: CurrentHost, q: str | None = Query(None, max_length=60), area_id: int | None = Query(None, ge=1),
               floor: str | None = Query(None, max_length=10), slot_type: str | None = Query(None, alias="type"),
               status: str | None = None, db: Session = Depends(get_db)):
    slots = db.scalars(select(Slot).order_by(Slot.area, Slot.floor, Slot.slot_code)).all()
    total = len(slots)
    maintenance = sum(1 for s in slots if s.status == SlotStatus.maintenance)
    floors = sorted({s.floor for s in slots}, key=floor_sort_key)
    areas = [{"id": a["id"], "name": a["name"]} for a in sorted(core.area_rows(db), key=lambda a: a["name"])]

    if q and q.strip():
        slots = [s for s in slots if q.strip().lower() in s.slot_code.lower()]
    if area_id:
        name = core.area_name_for_id(db, area_id)
        slots = [s for s in slots if s.area == name]
    if floor:
        slots = [s for s in slots if s.floor.lower() == floor.lower()]
    if slot_type:
        slots = [s for s in slots if s.slot_type.value.lower() == slot_type.lower()]
    if status:
        slots = [s for s in slots if s.status.name == status.lower()]
    up = _upcoming(db)
    return {
        "summary": {"total": total, "active": total - maintenance, "maintenance": maintenance},
        "items": [_out(db, s, up) for s in slots],
        "options": {"areas": areas, "floors": floors, "types": [t.value for t in HOST_TYPES]},
    }


@router.get("/{slot_id}")
def get_slot(slot_id: int, host: CurrentHost, db: Session = Depends(get_db)):
    return _out(db, _get(db, slot_id))


@router.post("", status_code=201)
def create_slot(payload: SlotIn, host: CurrentHost, db: Session = Depends(get_db)):
    lat, lng = _area_coords(db, payload.area)
    # reuse the stored spelling of an existing area ("dhanmondi" -> "Dhanmondi")
    existing = db.scalar(select(Slot.area).where(func.lower(Slot.area) == payload.area.lower()))
    area = existing or payload.area
    for _ in range(3):  # retry if two hosts grab the same auto ID at once
        letter = slot_code_letter(area)
        codes = db.scalars(select(Slot.slot_code).where(Slot.slot_code.like(f"{letter}-%"))).all()
        slot = Slot(slot_code=next_slot_code(area, list(codes)), area=area, floor=payload.floor,
                    slot_type=payload.slot_type, status=_status(payload.status), road_no=payload.road_no,
                    building_name=payload.building_name, latitude=lat, longitude=lng)
        db.add(slot)
        try:
            db.commit()
            db.refresh(slot)
            return _out(db, slot)
        except IntegrityError:
            db.rollback()
    raise HTTPException(status_code=409, detail="Could not generate a unique slot ID, try again.")


@router.put("/{slot_id}")
def update_slot(slot_id: int, payload: SlotIn, host: CurrentHost, db: Session = Depends(get_db)):
    s = _get(db, slot_id)  # the slot code is intentionally left untouched
    existing = db.scalar(select(Slot.area).where(func.lower(Slot.area) == payload.area.lower()))
    if s.area.lower() != payload.area.lower():
        s.latitude, s.longitude = _area_coords(db, payload.area)
    s.area = existing or payload.area
    s.floor, s.slot_type, s.status = payload.floor, payload.slot_type, _status(payload.status)
    s.road_no, s.building_name = payload.road_no, payload.building_name
    db.commit()
    db.refresh(s)
    return _out(db, s)


@router.patch("/{slot_id}/status")
def set_status(slot_id: int, payload: StatusIn, host: CurrentHost, db: Session = Depends(get_db)):
    s = _get(db, slot_id)
    s.status = _status(payload.status)
    db.commit()
    db.refresh(s)
    return _out(db, s)


@router.delete("/{slot_id}", status_code=204)
def delete_slot(slot_id: int, host: CurrentHost, db: Session = Depends(get_db)):
    s = _get(db, slot_id)
    used = db.scalar(select(Booking.id).where(Booking.slot_id == slot_id).limit(1)) or \
        db.scalar(select(ParkingSession.id).where(ParkingSession.slot_id == slot_id).limit(1))
    if used:
        raise HTTPException(status_code=409, detail=(
            "This slot has booking or parking history and cannot be deleted. "
            "Put it in maintenance mode instead."))
    db.delete(s)
    db.commit()
    return Response(status_code=204)

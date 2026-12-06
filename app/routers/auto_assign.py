"""Auto-assignment of the nearest slot (driver).

    GET  /api/v1/auto-assign/areas     known places (typing suggestions)
    POST /api/v1/auto-assign/preview   which slot would be assigned
    POST /api/v1/auto-assign/book      book the assigned slot, or one the driver picked (slot_id)

The driver types a preferred place ("Dhanmondi", "dhan", "Gulshan 2"). It is matched against area
names/addresses. Candidates are active slots whose type fits the vehicle and that are free for the
whole window, ranked: inside the place first, then distance, then floor level, then slot ID. When the
place has no free slot, the nearest slot within NEARBY_KM is used.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import CurrentDriver
from app.core.timeutil import local_iso, to_local_naive
from app.models import Slot, SlotStatus, SlotType, VehicleType
from app.services import booking_core as core
from app.services.assign_helpers import (
    NEARBY_KM, address_label, match_areas, normalize_place, rank_candidates, within_reach,
)

router = APIRouter(prefix="/api/v1/auto-assign", tags=["Auto-Assign Nearest Slot"])

# The auto-assign form offers these; each one maps to the slot type of the same name.
ASSIGN_TYPES = {"Car": SlotType.car, "Bike": SlotType.bike, "Electric": SlotType.electric,
                "Handicap": SlotType.handicap}


class AssignRequest(BaseModel):
    location: str = Field(min_length=2, max_length=100)
    vehicle_type: str
    start_at: datetime
    end_at: datetime
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("location")
    @classmethod
    def _clean_location(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(normalize_place(value)) < 2:
            raise ValueError("Enter a place name, e.g. Dhanmondi.")
        return value

    @field_validator("vehicle_type")
    @classmethod
    def _vt(cls, value: str) -> str:
        if value.title() not in ASSIGN_TYPES:
            raise ValueError("Vehicle type must be Car, Bike, Electric or Handicap.")
        return value.title()


class AssignBookRequest(AssignRequest):
    vehicle_plate: str = Field(min_length=2, max_length=30)
    slot_id: int | None = Field(default=None, gt=0)  # None = take the nearest


def _window(p: AssignRequest) -> tuple[datetime, datetime]:
    start, end = to_local_naive(p.start_at), to_local_naive(p.end_at)
    core.validate_window(start, end)
    return start, end


def _ranked(db: Session, p: AssignRequest, start: datetime, end: datetime):
    areas = core.area_rows(db)
    matched = match_areas(p.location, areas)
    if not matched:
        raise HTTPException(status_code=404, detail=(
            f'No parking area matches "{p.location}". Try an area name such as Dhanmondi or Gulshan.'))
    if p.latitude is not None and p.longitude is not None:
        origin = (p.latitude, p.longitude)
    else:
        pts = [(a["latitude"], a["longitude"]) for a in matched if a["latitude"] is not None]
        origin = (sum(x[0] for x in pts) / len(pts), sum(x[1] for x in pts) / len(pts)) if pts else None
    area_by_name = {a["name"].lower(): a for a in areas}
    busy = core.busy_slot_ids(db, start, end)
    stype = ASSIGN_TYPES[p.vehicle_type]
    candidates = []
    for s in db.scalars(select(Slot).where(Slot.slot_type == stype, Slot.status == SlotStatus.active)).all():
        if s.id in busy:
            continue
        a = area_by_name[s.area.lower()]
        candidates.append({"id": s.id, "code": s.slot_code, "area_id": a["id"], "floor": s.floor,
                           "slot_type": s.slot_type.value, "road_no": s.road_no, "building_name": s.building_name,
                           "area_name": s.area, "address": a["address"],
                           "latitude": s.latitude if s.latitude is not None else a["latitude"],
                           "longitude": s.longitude if s.longitude is not None else a["longitude"]})
    ranked = within_reach(rank_candidates(candidates, {a["id"] for a in matched}, origin))
    return matched, ranked


def _assigned(s: dict) -> dict:
    address = address_label(s["area_name"], s.get("road_no"), s.get("building_name")) \
        if s.get("road_no") or s.get("building_name") else s.get("address")
    return {"id": s["id"], "code": s["code"], "area_id": s["area_id"], "area_name": s["area_name"],
            "address": address, "floor": s["floor"], "type": s["slot_type"],
            "distance_km": s.get("distance_km"), "in_location": bool(s.get("in_location"))}


def _place_label(matched: list[dict]) -> str:
    names = [a["name"] for a in matched]
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _message(matched: list[dict], s: dict, vtype: str) -> tuple[bool, str]:
    if s.get("in_location"):
        return False, f"Nearest free {vtype} slot in {s['area_name']}: {s['code']} (floor {s['floor']})."
    away = f", {s['distance_km']} km away" if s.get("distance_km") is not None else ""
    return True, (f"{_place_label(matched)} has no free {vtype} slot for that time. "
                  f"Assigned the nearest slot around it: {s['code']} in {s['area_name']}{away}.")


def _no_slot(p: AssignRequest, matched: list[dict]) -> HTTPException:
    return HTTPException(status_code=409, detail=(
        f"No free {p.vehicle_type} slot in or around {_place_label(matched)} "
        f"(within {NEARBY_KM:g} km) for that time. Try a different time or place."))


@router.get("/areas")
def areas(user: CurrentDriver, db: Session = Depends(get_db)):
    out = []
    for a in core.area_rows(db):
        counts: dict[str, int] = {}
        for s in db.scalars(select(Slot).where(Slot.area == a["name"], Slot.status == SlotStatus.active)):
            counts[s.slot_type.value] = counts.get(s.slot_type.value, 0) + 1
        out.append({**a, "active_slots": counts})
    return sorted(out, key=lambda a: a["name"])


@router.post("/preview")
def preview(p: AssignRequest, user: CurrentDriver, db: Session = Depends(get_db)):
    start, end = _window(p)
    matched, ranked = _ranked(db, p, start, end)
    if not ranked:
        raise _no_slot(p, matched)
    fallback, message = _message(matched, ranked[0], p.vehicle_type)
    return {
        "location": p.location, "matched_areas": [a["name"] for a in matched], "slot": _assigned(ranked[0]),
        "fallback": fallback, "message": message, "radius_km": NEARBY_KM,
        "available": [_assigned(s) for s in ranked if s["in_location"]],
        "nearby": [_assigned(s) for s in ranked if not s["in_location"]][:10],
    }


@router.post("/book", status_code=201)
def assign_and_book(p: AssignBookRequest, user: CurrentDriver, db: Session = Depends(get_db)):
    start, end = _window(p)
    matched, ranked = _ranked(db, p, start, end)
    if p.slot_id is not None:  # only a slot that is still free and in/around the place may be picked
        ranked = [c for c in ranked if c["id"] == p.slot_id]
    vtype = VehicleType(p.vehicle_type)
    for cand in ranked:
        try:
            booking = core.create_booking(db, user, cand["id"], p.vehicle_plate, start, end, vehicle_type=vtype)
        except HTTPException as exc:
            if exc.status_code == 409 and isinstance(exc.detail, dict):  # taken a moment ago: try the next one
                continue
            raise
        fallback, message = _message(matched, cand, p.vehicle_type)
        if p.slot_id is not None:
            away = f", {cand['distance_km']} km away" if cand.get("distance_km") is not None else ""
            message = f"You picked {cand['code']} in {cand['area_name']}{away}."
        return {
            "id": booking.id, "user_id": user.id, "location": p.location,
            "matched_areas": [a["name"] for a in matched], "slot": _assigned(cand), "fallback": fallback,
            "message": message, "vehicle_plate": booking.vehicle.plate_number,
            "start_at": local_iso(start), "end_at": local_iso(end), "status": "pending",
        }
    if p.slot_id is not None:
        raise HTTPException(status_code=409, detail=(
            "That slot is no longer free for this time, or it is not in or around "
            f"{_place_label(matched)}. Press Find nearest slot again to refresh the list."))
    raise _no_slot(p, matched)

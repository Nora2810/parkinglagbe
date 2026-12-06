"""Driver's registered vehicles (the Parking History page lists these)."""
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import CurrentUser
from app.models import Booking, Vehicle, VehicleType
from app.services.booking_core import normalize_plate

router = APIRouter(prefix="/api/vehicles", tags=["Vehicles"])


class VehicleIn(BaseModel):
    plate_number: str = Field(min_length=2, max_length=30)
    vehicle_type: VehicleType


def _json(v: Vehicle) -> dict:
    return {"id": v.id, "plate_number": v.plate_number, "vehicle_type": v.vehicle_type.value}


@router.get("/ping")
def ping():
    return {"module": "vehicles", "status": "ok"}


@router.get("")
def list_vehicles(user: CurrentUser, db: Session = Depends(get_db)):
    rows = db.scalars(select(Vehicle).where(Vehicle.owner_id == user.id).order_by(Vehicle.created_at)).all()
    return [_json(v) for v in rows]


@router.post("", status_code=201)
def add_vehicle(body: VehicleIn, user: CurrentUser, db: Session = Depends(get_db)):
    plate = normalize_plate(body.plate_number)
    if db.scalar(select(Vehicle.id).where(Vehicle.plate_number == plate)):
        raise HTTPException(status_code=409, detail="This plate number is already registered.")
    v = Vehicle(owner_id=user.id, plate_number=plate, vehicle_type=body.vehicle_type)
    db.add(v)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This plate number is already registered.")
    db.refresh(v)
    return _json(v)


@router.delete("/{vehicle_id}", status_code=204)
def delete_vehicle(vehicle_id: int, user: CurrentUser, db: Session = Depends(get_db)):
    v = db.get(Vehicle, vehicle_id)
    if v is None or v.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    if db.scalar(select(Booking.id).where(Booking.vehicle_id == v.id)):
        raise HTTPException(status_code=409, detail="This vehicle has booking history and cannot be removed.")
    db.delete(v)
    db.commit()
    return Response(status_code=204)

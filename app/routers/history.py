"""Vehicle Parking History module.

A driver opens any of their registered vehicles and sees ONE timeline of
bookings, fines (with status) and payments, filterable by date range.
"""
import csv
import io
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import Role, User, Vehicle
from app.schemas.history import VehicleCard, VehicleHistory, VehicleInfo
from app.services import history_service as svc

router = APIRouter(prefix="/api/history", tags=["Vehicle Parking History"])

Kind = Literal["all", "booking", "fine", "payment"]


def _get_vehicle_or_404(db: Session, vehicle_id: int, user: User) -> Vehicle:
    vehicle = db.get(Vehicle, vehicle_id)
    # Drivers can only open their own vehicles; hosts can open any (support/audit).
    if vehicle is None or (vehicle.owner_id != user.id and user.role != Role.host):
        raise HTTPException(status_code=404, detail="Vehicle not found")
    return vehicle


def _check_dates(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=400, detail="'From' date must not be after 'To' date")


@router.get("/ping")
def ping():
    return {"module": "history", "status": "ok"}


@router.get("/vehicles", response_model=list[VehicleCard])
def my_vehicles(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The logged-in user's registered vehicles, each with a small lifetime summary."""
    vehicles = db.scalars(
        select(Vehicle).where(Vehicle.owner_id == user.id).order_by(Vehicle.created_at)
    ).all()
    return [svc.vehicle_card(db, v) for v in vehicles]


@router.get("/vehicles/{vehicle_id}", response_model=VehicleHistory)
def vehicle_history(
    vehicle_id: int,
    date_from: date | None = Query(None, description="YYYY-MM-DD (inclusive)"),
    date_to: date | None = Query(None, description="YYYY-MM-DD (inclusive)"),
    kind: Kind = Query("all", description="all | booking | fine | payment"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Full timeline + spending summary for one vehicle.

    The summary always covers the whole date range (all kinds); `kind` only
    narrows the timeline list.
    """
    _check_dates(date_from, date_to)
    vehicle = _get_vehicle_or_404(db, vehicle_id, user)

    items = svc.build_items(db, vehicle, date_from, date_to)
    summary = svc.build_summary(items)
    shown = items if kind == "all" else [i for i in items if i.kind == kind]

    return VehicleHistory(
        vehicle=VehicleInfo(
            id=vehicle.id,
            plate_number=vehicle.plate_number,
            vehicle_type=vehicle.vehicle_type.value,
        ),
        date_from=date_from.isoformat() if date_from else None,
        date_to=date_to.isoformat() if date_to else None,
        summary=summary,
        total=len(shown),
        limit=limit,
        offset=offset,
        items=shown[offset : offset + limit],
    )


@router.get("/vehicles/{vehicle_id}/export.csv")
def export_csv(
    vehicle_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    kind: Kind = "all",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Download the (filtered) timeline as a CSV so drivers can keep their own records."""
    _check_dates(date_from, date_to)
    vehicle = _get_vehicle_or_404(db, vehicle_id, user)
    items = svc.build_items(db, vehicle, date_from, date_to)
    if kind != "all":
        items = [i for i in items if i.kind == kind]

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Type", "Slot", "Details", "Duration (min)", "Status", "Amount (BDT)"])
    for i in items:
        slot = duration = ""
        if i.kind == "booking":
            b = i.booking
            slot = b.slot.slot_code
            duration = b.actual_minutes if b.actual_minutes is not None else round(b.booked_hours * 60)
            details = f"Booking #{b.booking_id}, {b.start_time:%d %b %H:%M} - {b.end_time:%H:%M}"
        elif i.kind == "fine":
            f = i.fine
            slot = f.slot.slot_code if f.slot else ""
            duration = f.overstay_minutes
            details = f"Overstay fine #{f.violation_id}" + (f" (waived: {f.waive_reason})" if f.waive_reason else "")
        else:
            p = i.payment
            slot = p.slot_code or ""
            details = f"{p.purpose.title()} payment #{p.payment_id} via {p.method}"
        w.writerow([i.occurred_at.strftime("%Y-%m-%d %H:%M"), i.kind.title(), slot, details,
                    duration, i.status, f"{i.amount:.2f}"])

    filename = f"parking-history-{vehicle.plate_number}.csv".replace(" ", "_")
    return Response(
        content="\ufeff" + buf.getvalue(),  # BOM so Excel opens it correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

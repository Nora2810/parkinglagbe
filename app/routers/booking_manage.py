"""Booking Modification & Cancellation module (driver side).

Separate from routers/bookings.py (booking creation) so the two can be merged independently.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import User
from app.schemas.booking_manage import (
    BookingItem,
    BookingList,
    CancelPreview,
    CancelResult,
    ChangePreview,
    ChangeRequest,
)
from app.services import booking_core as core
from app.services import booking_manage_service as svc

router = APIRouter(prefix="/api/my-bookings", tags=["Booking Modification & Cancellation"])

Scope = Literal["upcoming", "past", "cancelled", "all"]


@router.get("/ping")
def ping():
    return {"module": "booking_manage", "status": "ok"}


@router.get("", response_model=BookingList)
def my_bookings(
    scope: Scope = Query("upcoming", description="upcoming | past | cancelled | all"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The logged-in driver's bookings, each with what they can do right now."""
    rows = svc.list_bookings(db, user.id, scope)
    now = svc.now_local()
    return BookingList(
        scope=scope,
        total=len(rows),
        items=[svc.to_item(db, b, now) for b in rows],
        refund_period_minutes=svc.refund_period_minutes(db),
    )


@router.get("/{booking_id}", response_model=BookingItem)
def get_booking(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return svc.to_item(db, svc.get_owned_booking(db, booking_id, user.id))


@router.post("/{booking_id}/preview-change", response_model=ChangePreview)
def preview_change(
    booking_id: int, body: ChangeRequest,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """Dry run: is the new time free, and what would it cost? Saves nothing."""
    b = svc.get_owned_booking(db, booking_id, user.id)
    return svc.preview_change(db, b, body.start_time, body.end_time)


@router.patch("/{booking_id}", response_model=BookingItem)
def change_booking(
    booking_id: int, body: ChangeRequest,
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """Change the date/time. Same conflict check as a new booking; only before it starts."""
    b = svc.get_owned_booking(db, booking_id, user.id)
    b = svc.modify_booking(db, b, body.start_time, body.end_time)
    return svc.to_item(db, b)


@router.post("/{booking_id}/pay", response_model=BookingItem)
def pay(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Pre-payment for a Pending booking (demo gateway): booking becomes Confirmed."""
    b = svc.get_owned_booking(db, booking_id, user.id)
    reason = svc.lock_reason(db, b)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    return svc.to_item(db, core.pay_booking(db, b))


@router.get("/{booking_id}/cancel-preview", response_model=CancelPreview)
def cancel_preview(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """How much money comes back if the driver cancels right now."""
    return svc.preview_cancel(db, svc.get_owned_booking(db, booking_id, user.id))


@router.post("/{booking_id}/cancel", response_model=CancelResult)
def cancel(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Cancel: refund the pre-paid amount inside the refund period, nothing after it.
    The slot is released immediately."""
    b = svc.get_owned_booking(db, booking_id, user.id)
    b, refund, msg = svc.cancel_booking(db, b)
    return CancelResult(booking=svc.to_item(db, b), refund_amount=refund, message=msg)

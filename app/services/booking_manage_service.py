"""Rules for viewing, modifying and cancelling a driver's bookings.

Rules implemented (from the project spec):
  * only bookings that have NOT started yet can be changed or cancelled;
  * a modification goes through the same slot-overlap check as a new booking;
  * cancelling inside the refund period refunds the pre-paid amount, later = no refund;
  * a cancelled booking is ignored by the overlap check, so its slot is free immediately.

ASSUMPTION (change in `refund_window_end` if your group decides differently):
  the refund period is `refund_period_minutes` (system_settings, default 60) counted
  from the moment the booking was created.
"""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    Booking,
    BookingStatus,
    DiscountType,
    ParkingSession,
    Payment,
    PaymentStatus,
    Slot,
    SlotStatus,
    SystemSetting,
)
from app.schemas.booking_manage import (
    BookingItem,
    CancelPreview,
    ChangePreview,
)
from app.schemas.history import SlotInfo

MAX_HOURS = 24  # safety limit for one booking (stops typos like year 2099)
DEFAULT_REFUND_MINUTES = 60


# ---------------------------------------------------------------- time helpers
def now_local() -> datetime:
    """Booking start/end are stored as naive server-local times (same as seed.py)."""
    return datetime.now()


def _naive(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=None) if dt is not None and dt.tzinfo else dt


def _utc(dt: datetime) -> datetime:
    """created_at is stored in UTC; DB drivers may hand it back without tzinfo."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _to_local_naive(dt_utc: datetime) -> datetime:
    return dt_utc.astimezone().replace(tzinfo=None)


# ---------------------------------------------------------------- refund policy
def refund_period_minutes(db: Session) -> int:
    row = db.get(SystemSetting, "refund_period_minutes")
    try:
        return max(0, int(row.value)) if row else DEFAULT_REFUND_MINUTES
    except (TypeError, ValueError):
        return DEFAULT_REFUND_MINUTES


def refund_window_end(db: Session, booking: Booking) -> datetime | None:
    """UTC moment when free-refund period ends (booking creation + N minutes)."""
    if booking.created_at is None:
        return None
    return _utc(booking.created_at) + timedelta(minutes=refund_period_minutes(db))


def is_refund_eligible(db: Session, booking: Booking) -> bool:
    end = refund_window_end(db, booking)
    return end is not None and datetime.now(timezone.utc) <= end


def amount_paid(db: Session, booking_id: int) -> float:
    payments = db.scalars(
        select(Payment).where(Payment.booking_id == booking_id, Payment.status == PaymentStatus.paid)
    ).all()
    return round(sum(p.amount for p in payments), 2)


def _latest_payment_status(db: Session, booking_id: int) -> str | None:
    p = db.scalars(
        select(Payment).where(Payment.booking_id == booking_id).order_by(Payment.created_at.desc(), Payment.id.desc())
    ).first()
    return p.status.value if p else None


# ---------------------------------------------------------------- state rules
def lock_reason(db: Session, booking: Booking, now: datetime | None = None) -> str | None:
    """None = driver may modify/cancel. Otherwise a human-readable reason."""
    now = now or now_local()
    if booking.status == BookingStatus.cancelled:
        return "This booking is already cancelled."
    if _naive(booking.start_time) <= now:
        return "This booking has already started, so it can no longer be changed."
    started = db.scalar(select(ParkingSession.id).where(ParkingSession.booking_id == booking.id))
    if started:
        return "The vehicle has already entered, so this booking can no longer be changed."
    return None


def to_item(db: Session, b: Booking, now: datetime | None = None) -> BookingItem:
    now = now or now_local()
    reason = lock_reason(db, b, now)
    paid = amount_paid(db, b.id)
    deadline = refund_window_end(db, b)
    eligible = reason is None and is_refund_eligible(db, b)
    s: Slot = b.slot
    return BookingItem(
        id=b.id,
        vehicle_id=b.vehicle_id,
        plate_number=b.vehicle.plate_number,
        vehicle_type=b.vehicle.vehicle_type.value,
        slot=SlotInfo(slot_code=s.slot_code, area=s.area, floor=s.floor,
                      building_name=s.building_name, road_no=s.road_no),
        start_time=_naive(b.start_time),
        end_time=_naive(b.end_time),
        duration_hours=b.duration_hours,
        hourly_rate=b.hourly_rate,
        estimated_fee=b.estimated_fee,
        discount_amount=b.discount_amount or 0,
        total_amount=b.total_amount,
        status=b.status.value,
        created_at=_to_local_naive(_utc(b.created_at)) if b.created_at else None,
        cancelled_at=_to_local_naive(_utc(b.cancelled_at)) if b.cancelled_at else None,
        amount_paid=paid,
        payment_status=_latest_payment_status(db, b.id),
        refund_amount=b.refund_amount or 0,
        can_modify=reason is None,
        can_cancel=reason is None,
        locked_reason=reason,
        refund_eligible=eligible,
        refund_deadline=_to_local_naive(deadline) if deadline else None,
        refund_if_cancelled=paid if eligible else 0,
        can_pay=reason is None and b.status == BookingStatus.pending and paid <= 0,
    )


# ---------------------------------------------------------------- queries
def get_owned_booking(db: Session, booking_id: int, user_id: int) -> Booking:
    b = db.scalar(
        select(Booking)
        .options(joinedload(Booking.slot), joinedload(Booking.vehicle), joinedload(Booking.voucher))
        .where(Booking.id == booking_id, Booking.user_id == user_id)
    )
    if b is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    return b


def list_bookings(db: Session, user_id: int, scope: str) -> list[Booking]:
    now = now_local()
    rows = db.scalars(
        select(Booking)
        .options(joinedload(Booking.slot), joinedload(Booking.vehicle))
        .where(Booking.user_id == user_id)
    ).all()
    if scope == "upcoming":
        rows = [b for b in rows if b.status != BookingStatus.cancelled and _naive(b.start_time) > now]
        rows.sort(key=lambda b: b.start_time)
    elif scope == "cancelled":
        rows = [b for b in rows if b.status == BookingStatus.cancelled]
        rows.sort(key=lambda b: b.start_time, reverse=True)
    elif scope == "past":
        rows = [b for b in rows if b.status != BookingStatus.cancelled and _naive(b.start_time) <= now]
        rows.sort(key=lambda b: b.start_time, reverse=True)
    else:  # all
        rows.sort(key=lambda b: b.start_time, reverse=True)
    return rows


# ---------------------------------------------------------------- pricing + conflict
def compute_pricing(b: Booking, start: datetime, end: datetime) -> dict:
    """Same fee breakdown as a new booking: rate x hours - voucher discount."""
    hours = round((end - start).total_seconds() / 3600, 2)
    fee = round(b.hourly_rate * hours, 2)
    discount = 0.0
    v = b.voucher
    if v is not None:
        if v.discount_type == DiscountType.percent:
            discount = fee * v.discount_value / 100
        else:
            discount = min(v.discount_value, fee)
    discount = round(min(discount, fee), 2)
    return {"hours": hours, "fee": fee, "discount": discount, "total": round(fee - discount, 2)}


def find_conflict(db: Session, slot_id: int, start: datetime, end: datetime, exclude_id: int) -> Booking | None:
    """Overlap rule: new.start < existing.end AND new.end > existing.start.
    Cancelled bookings never block, which is how a cancel frees the slot immediately."""
    return db.scalars(
        select(Booking)
        .where(
            Booking.slot_id == slot_id,
            Booking.id != exclude_id,
            Booking.status != BookingStatus.cancelled,
            Booking.start_time < end,
            Booking.end_time > start,
        )
        .order_by(Booking.start_time)
    ).first()


def validate_change(db: Session, b: Booking, start: datetime, end: datetime) -> str | None:
    """Return an error message, or None if the new time is acceptable."""
    start, end = _naive(start), _naive(end)
    if end <= start:
        return "End time must be after the start time."
    if start <= now_local():
        return "The new start time must be in the future."
    if (end - start) > timedelta(hours=MAX_HOURS):
        return f"A booking can be at most {MAX_HOURS} hours long."
    if b.slot.status != SlotStatus.active:
        return f"Slot {b.slot.slot_code} is under maintenance and cannot be booked."
    other = find_conflict(db, b.slot_id, start, end, b.id)
    if other is not None:
        return (f"Slot {b.slot.slot_code} is already booked from "
                f"{other.start_time:%d %b %H:%M} to {other.end_time:%d %b %H:%M}.")
    return None


# ---------------------------------------------------------------- actions
def preview_change(db: Session, b: Booking, start: datetime, end: datetime) -> ChangePreview:
    start, end = _naive(start), _naive(end)
    paid = amount_paid(db, b.id)
    reason = lock_reason(db, b)
    if reason:
        return ChangePreview(valid=False, message=reason, amount_paid=paid)
    err = validate_change(db, b, start, end)
    if err:
        # still show prices for sane ranges so the driver sees the effect
        return ChangePreview(valid=False, message=err, conflict="already booked" in err, amount_paid=paid)
    p = compute_pricing(b, start, end)
    changed = start != _naive(b.start_time) or end != _naive(b.end_time)
    return ChangePreview(
        valid=changed,
        message=None if changed else "Nothing changed. Pick a different date or time.",
        changed=changed,
        hours=p["hours"], estimated_fee=p["fee"], discount_amount=p["discount"], total_amount=p["total"],
        amount_paid=paid, difference=round(p["total"] - paid, 2),
    )


def modify_booking(db: Session, b: Booking, start: datetime, end: datetime) -> Booking:
    reason = lock_reason(db, b)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    start, end = _naive(start), _naive(end)

    # Lock the slot row so two drivers cannot grab the same time at once (MySQL/TiDB).
    db.execute(select(Slot.id).where(Slot.id == b.slot_id).with_for_update())

    err = validate_change(db, b, start, end)
    if err:
        raise HTTPException(status_code=409 if "already booked" in err else 400, detail=err)
    if start == _naive(b.start_time) and end == _naive(b.end_time):
        raise HTTPException(status_code=400, detail="Nothing changed. Pick a different date or time.")

    p = compute_pricing(b, start, end)
    b.start_time, b.end_time = start, end
    b.duration_hours = p["hours"]
    b.estimated_fee = p["fee"]
    b.discount_amount = p["discount"]
    b.total_amount = p["total"]
    db.commit()
    db.refresh(b)
    return b


def preview_cancel(db: Session, b: Booking) -> CancelPreview:
    reason = lock_reason(db, b)
    paid = amount_paid(db, b.id)
    deadline = refund_window_end(db, b)
    deadline_local = _to_local_naive(deadline) if deadline else None
    if reason:
        return CancelPreview(booking_id=b.id, refund_eligible=False, refund_amount=0, amount_paid=paid,
                             refund_deadline=deadline_local, message=reason)
    eligible = is_refund_eligible(db, b)
    if paid <= 0:
        msg = "You have not paid anything for this booking, so there is nothing to refund."
        return CancelPreview(booking_id=b.id, refund_eligible=eligible, refund_amount=0, amount_paid=0,
                             refund_deadline=deadline_local, message=msg)
    if eligible:
        msg = f"You are inside the refund period, so ৳{paid:g} will be refunded."
        return CancelPreview(booking_id=b.id, refund_eligible=True, refund_amount=paid, amount_paid=paid,
                             refund_deadline=deadline_local, message=msg)
    msg = (f"The refund period ended at {deadline_local:%d %b %Y %H:%M}. "
           f"If you cancel now, the ৳{paid:g} you paid will NOT be refunded.")
    return CancelPreview(booking_id=b.id, refund_eligible=False, refund_amount=0, amount_paid=paid,
                         refund_deadline=deadline_local, message=msg)


def cancel_booking(db: Session, b: Booking) -> tuple[Booking, float, str]:
    reason = lock_reason(db, b)
    if reason:
        raise HTTPException(status_code=409, detail=reason)

    paid = amount_paid(db, b.id)
    refund = paid if (paid > 0 and is_refund_eligible(db, b)) else 0.0

    b.status = BookingStatus.cancelled          # <- frees the slot (overlap check skips Cancelled)
    b.cancelled_at = datetime.now(timezone.utc)
    b.refund_amount = refund
    for p in db.scalars(select(Payment).where(Payment.booking_id == b.id)):
        if p.status == PaymentStatus.paid and refund > 0:
            p.status = PaymentStatus.refunded
        elif p.status == PaymentStatus.pending:
            p.status = PaymentStatus.failed  # an unfinished payment must not complete for a cancelled booking
    db.commit()
    db.refresh(b)

    if refund > 0:
        msg = f"Booking cancelled. ৳{refund:g} will be refunded."
    elif paid > 0:
        msg = "Booking cancelled. No refund, because the refund period had ended."
    else:
        msg = "Booking cancelled."
    return b, refund, msg

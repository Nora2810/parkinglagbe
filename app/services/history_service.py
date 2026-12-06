"""Builds the complete parking history (bookings + fines + payments) of ONE vehicle.

Data comes from existing tables only (no new tables):
  bookings, parking_sessions, violations, payments, slots.
"""
from collections import defaultdict
from datetime import date, datetime, time

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    Booking,
    BookingStatus,
    ParkingSession,
    Payment,
    PaymentStatus,
    SessionStatus,
    Vehicle,
    Violation,
    ViolationStatus,
)
from app.schemas.history import (
    BookingEvent,
    FineEvent,
    HistorySummary,
    MonthlySpend,
    PaymentEvent,
    SlotInfo,
    TimelineItem,
    VehicleCard,
)

_KIND_ORDER = {"booking": 0, "fine": 1, "payment": 2}
# Money that actually left the driver's pocket (a refunded payment was paid first).
_COUNTED = (PaymentStatus.paid, PaymentStatus.refunded)


def _naive(dt: datetime | None) -> datetime | None:
    """DB columns mix tz-aware and naive datetimes; compare everything as naive."""
    return dt.replace(tzinfo=None) if dt is not None and dt.tzinfo else dt


def _slot_info(slot) -> SlotInfo | None:
    if slot is None:
        return None
    return SlotInfo(
        slot_code=slot.slot_code,
        area=slot.area,
        floor=slot.floor,
        building_name=slot.building_name,
        road_no=slot.road_no,
    )


def _in_range(dt: datetime, start: datetime | None, end: datetime | None) -> bool:
    return (start is None or dt >= start) and (end is None or dt <= end)


def _month(dt: datetime) -> str:
    return dt.strftime("%Y-%m")


def build_items(
    db: Session, vehicle: Vehicle, date_from: date | None = None, date_to: date | None = None
) -> list[TimelineItem]:
    """All timeline items for the vehicle inside the date range, newest first."""
    start = datetime.combine(date_from, time.min) if date_from else None
    end = datetime.combine(date_to, time.max) if date_to else None
    now = datetime.now()

    bookings = db.scalars(
        select(Booking).options(joinedload(Booking.slot)).where(Booking.vehicle_id == vehicle.id)
    ).all()
    booking_by_id = {b.id: b for b in bookings}

    sessions = db.scalars(
        select(ParkingSession)
        .options(joinedload(ParkingSession.slot))
        .where(ParkingSession.vehicle_id == vehicle.id)
        .order_by(ParkingSession.entry_time)
    ).all()
    session_by_booking = {s.booking_id: s for s in sessions}  # latest session wins
    session_by_id = {s.id: s for s in sessions}

    violations = db.scalars(select(Violation).where(Violation.vehicle_id == vehicle.id)).all()
    violation_ids = [v.id for v in violations]

    pay_filter = [Payment.booking_id.in_(list(booking_by_id) or [0])]
    if violation_ids:
        pay_filter.append(Payment.violation_id.in_(violation_ids))

    payments = db.scalars(select(Payment).where(or_(*pay_filter))).all()

    # latest payment per booking / per fine (to show "payment status" on those cards)
    pay_by_booking: dict[int, Payment] = {}
    for p in sorted(payments, key=lambda x: _naive(x.created_at) or datetime.min):
        if p.booking_id:
            pay_by_booking[p.booking_id] = p

    items: list[TimelineItem] = []

    # ---- bookings ----
    for b in bookings:
        when = _naive(b.start_time)
        if not _in_range(when, start, end):
            continue
        s = session_by_booking.get(b.id)
        actual = None
        if s is not None:
            entry = _naive(s.entry_time)
            leave = _naive(s.exit_time) or (now if s.status == SessionStatus.active else None)
            if leave is not None:
                actual = max(0, int((leave - entry).total_seconds() // 60))
        pay = pay_by_booking.get(b.id)
        items.append(
            TimelineItem(
                kind="booking",
                occurred_at=when,
                status=b.status.value,
                amount=b.total_amount,
                booking=BookingEvent(
                    booking_id=b.id,
                    slot=_slot_info(b.slot),
                    start_time=when,
                    end_time=_naive(b.end_time),
                    booked_hours=b.duration_hours,
                    hourly_rate=b.hourly_rate,
                    estimated_fee=b.estimated_fee,
                    discount_amount=b.discount_amount or 0,
                    total_amount=b.total_amount,
                    refund_amount=b.refund_amount or 0,
                    booking_status=b.status.value,
                    payment_status=pay.status.value if pay else None,
                    entry_time=_naive(s.entry_time) if s else None,
                    exit_time=_naive(s.exit_time) if s else None,
                    actual_minutes=actual,
                    session_status=s.status.value if s else None,
                    is_overstay=bool(s.is_overstay) if s else False,
                ),
            )
        )

    # ---- fines ----
    for v in violations:
        when = _naive(v.created_at)
        if not _in_range(when, start, end):
            continue
        s = session_by_id.get(v.session_id)
        items.append(
            TimelineItem(
                kind="fine",
                occurred_at=when,
                status=v.status.value,
                amount=v.fine_amount,
                fine=FineEvent(
                    violation_id=v.id,
                    booking_id=s.booking_id if s else None,
                    slot=_slot_info(s.slot) if s else None,
                    overstay_minutes=v.overstay_minutes,
                    fine_amount=v.fine_amount,
                    fine_status=v.status.value,
                    waive_reason=v.waive_reason,
                ),
            )
        )

    # ---- payments ----
    fine_by_id = {v.id: v for v in violations}
    for p in payments:
        when = _naive(p.paid_at) or _naive(p.created_at)
        if not _in_range(when, start, end):
            continue
        slot_code = None
        if p.booking_id and p.booking_id in booking_by_id:
            slot_code = booking_by_id[p.booking_id].slot.slot_code
        elif p.violation_id and p.violation_id in fine_by_id:
            s = session_by_id.get(fine_by_id[p.violation_id].session_id)
            slot_code = s.slot.slot_code if s and s.slot else None
        items.append(
            TimelineItem(
                kind="payment",
                occurred_at=when,
                status=p.status.value,
                amount=p.amount,
                payment=PaymentEvent(
                    payment_id=p.id,
                    purpose="booking" if p.booking_id else "fine",
                    related_id=p.booking_id or p.violation_id,
                    slot_code=slot_code,
                    amount=p.amount,
                    method=p.method.value,
                    payment_status=p.status.value,
                    transaction_id=p.transaction_id,
                ),
            )
        )

    items.sort(key=lambda i: (i.occurred_at, _KIND_ORDER[i.kind]), reverse=True)
    return items


def build_summary(items: list[TimelineItem]) -> HistorySummary:
    bookings = [i.booking for i in items if i.kind == "booking"]
    fines = [i.fine for i in items if i.kind == "fine"]
    pays = [i.payment for i in items if i.kind == "payment"]

    paid_b = sum(p.amount for p in pays if p.purpose == "booking" and p.payment_status in {s.value for s in _COUNTED})
    paid_f = sum(p.amount for p in pays if p.purpose == "fine" and p.payment_status in {s.value for s in _COUNTED})
    refunded = sum(b.refund_amount for b in bookings)

    def fine_sum(status: ViolationStatus) -> float:
        return sum(f.fine_amount for f in fines if f.fine_status == status.value)

    # month-by-month spending (payments by paid date, refunds by cancel/start date)
    monthly: dict[str, dict[str, float]] = defaultdict(lambda: {"bookings": 0.0, "fines": 0.0, "refunds": 0.0})
    counted = {s.value for s in _COUNTED}
    for i in items:
        if i.kind == "payment" and i.payment.payment_status in counted:
            key = "bookings" if i.payment.purpose == "booking" else "fines"
            monthly[_month(i.occurred_at)][key] += i.payment.amount
        elif i.kind == "booking" and i.booking.refund_amount:
            monthly[_month(i.occurred_at)]["refunds"] += i.booking.refund_amount
    monthly_list = [
        MonthlySpend(
            month=m,
            bookings=round(v["bookings"], 2),
            fines=round(v["fines"], 2),
            refunds=round(v["refunds"], 2),
            net=round(v["bookings"] + v["fines"] - v["refunds"], 2),
        )
        for m, v in sorted(monthly.items())
    ]

    return HistorySummary(
        bookings_total=len(bookings),
        bookings_cancelled=sum(1 for b in bookings if b.booking_status == BookingStatus.cancelled.value),
        total_parked_minutes=sum(b.actual_minutes or 0 for b in bookings),
        fines_total=len(fines),
        fines_pending_amount=round(fine_sum(ViolationStatus.pending), 2),
        fines_paid_amount=round(fine_sum(ViolationStatus.paid), 2),
        fines_waived_amount=round(fine_sum(ViolationStatus.waived), 2),
        paid_for_bookings=round(paid_b, 2),
        paid_for_fines=round(paid_f, 2),
        refunded=round(refunded, 2),
        total_paid=round(paid_b + paid_f, 2),
        net_spent=round(max(0.0, paid_b + paid_f - refunded), 2),
        monthly=monthly_list,
    )


def vehicle_card(db: Session, vehicle: Vehicle) -> VehicleCard:
    items = build_items(db, vehicle)
    summary = build_summary(items)
    starts = [i.occurred_at for i in items if i.kind == "booking" and i.status != BookingStatus.cancelled.value]
    return VehicleCard(
        id=vehicle.id,
        plate_number=vehicle.plate_number,
        vehicle_type=vehicle.vehicle_type.value,
        bookings_total=summary.bookings_total,
        net_spent=summary.net_spent,
        pending_fines_amount=summary.fines_pending_amount,
        last_parked_at=max(starts) if starts else None,
    )

"""Booking rules shared by the availability page, the booking-conflict page, auto-assign and
the booking-management module, so there is exactly ONE implementation of:

  * which vehicle may use which slot type,
  * price = hourly rate x hours - voucher,
  * the overlap (conflict) check and "alternative slots",
  * area grouping (areas are derived from slots, an area id = the smallest slot id inside it).
"""
from datetime import datetime, timedelta
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timeutil import local_iso, now_local
from app.models import (
    Booking, BookingStatus, DiscountType, ParkingSession, Payment, PaymentMethod, PaymentStatus,
    Rate, SessionStatus, Slot, SlotStatus, SlotType, User, Vehicle, VehicleType, Voucher,
)

MAX_HOURS = 24

# Which vehicle types may park in which slot type ("Type restrictions").
SLOT_ACCEPTS: dict[SlotType, set[VehicleType]] = {
    SlotType.standard: {VehicleType.car, VehicleType.bike},
    SlotType.car: {VehicleType.car},
    SlotType.bike: {VehicleType.bike},
    SlotType.electric: {VehicleType.electric},
    SlotType.handicap: {VehicleType.handicap},
}
# Vehicle type to assume when a plate is new and the driver only picked a slot.
DEFAULT_VEHICLE_FOR_SLOT: dict[SlotType, VehicleType] = {
    SlotType.standard: VehicleType.car, SlotType.car: VehicleType.car, SlotType.bike: VehicleType.bike,
    SlotType.electric: VehicleType.electric, SlotType.handicap: VehicleType.handicap,
}
TYPE_CODE = {SlotType.standard: "STD", SlotType.car: "CAR", SlotType.bike: "BIKE",
             SlotType.electric: "EV", SlotType.handicap: "HC"}


def slots_for_vehicle(vehicle_type: VehicleType) -> list[SlotType]:
    return [st for st, vts in SLOT_ACCEPTS.items() if vehicle_type in vts]


def hourly_rate(db: Session, vehicle_type: VehicleType, slot_type: SlotType) -> float:
    """Rate for (vehicle, slot); Car/Bike slots use the Standard row of the rates table."""
    lookup = SlotType.standard if slot_type in (SlotType.car, SlotType.bike) else slot_type
    rate = db.scalar(select(Rate.hourly_rate).where(Rate.vehicle_type == vehicle_type, Rate.slot_type == lookup))
    if rate is None:
        rate = db.scalar(select(Rate.hourly_rate).where(Rate.vehicle_type == vehicle_type,
                                                        Rate.slot_type == SlotType.standard))
    return float(rate if rate is not None else 50.0)


# ------------------------------------------------------------------ areas (derived from slots)
def area_rows(db: Session) -> list[dict]:
    """One row per area: id (= smallest slot id), name, address, centre coordinates."""
    first = db.execute(select(Slot.area, func.min(Slot.id)).group_by(Slot.area)).all()
    out = []
    for name, first_id in sorted(first, key=lambda r: r[1]):
        slots = db.scalars(select(Slot).where(Slot.area == name).order_by(Slot.id)).all()
        pts = [(s.latitude, s.longitude) for s in slots if s.latitude is not None and s.longitude is not None]
        head = slots[0]
        address = head.building_name or (f"Road {head.road_no}" if head.road_no else None)
        out.append({
            "id": int(first_id), "name": name, "address": address,
            "latitude": sum(p[0] for p in pts) / len(pts) if pts else None,
            "longitude": sum(p[1] for p in pts) / len(pts) if pts else None,
        })
    return out


def area_name_for_id(db: Session, area_id: int) -> str | None:
    return next((a["name"] for a in area_rows(db) if a["id"] == area_id), None)


def area_id_for_name(db: Session, name: str) -> int | None:
    return next((a["id"] for a in area_rows(db) if a["name"].lower() == name.lower()), None)


# ------------------------------------------------------------------ availability
def busy_slot_ids(db: Session, start: datetime, end: datetime) -> set[int]:
    """Slots with a live booking or a vehicle inside that overlaps [start, end)."""
    booked = db.scalars(select(Booking.slot_id).where(
        Booking.status != BookingStatus.cancelled, Booking.start_time < end, Booking.end_time > start)).all()
    inside = db.scalars(select(ParkingSession.slot_id).where(
        ParkingSession.status == SessionStatus.active, ParkingSession.entry_time < end)).all()
    return set(booked) | set(inside)


def find_conflict(db: Session, slot_id: int, start: datetime, end: datetime,
                  exclude_id: int | None = None) -> Booking | None:
    """new.start < existing.end AND new.end > existing.start. Cancelled bookings never block."""
    q = select(Booking).where(Booking.slot_id == slot_id, Booking.status != BookingStatus.cancelled,
                              Booking.start_time < end, Booking.end_time > start)
    if exclude_id is not None:
        q = q.where(Booking.id != exclude_id)
    return db.scalars(q.order_by(Booking.start_time)).first()


def alternative_slots(db: Session, slot: Slot, start: datetime, end: datetime, limit: int = 10) -> list[dict]:
    """Same-type free slots for the window, same area first."""
    busy = busy_slot_ids(db, start, end)
    rows = db.scalars(select(Slot).where(Slot.slot_type == slot.slot_type, Slot.id != slot.id,
                                         Slot.status == SlotStatus.active)).all()
    rows = [s for s in rows if s.id not in busy]
    rows.sort(key=lambda s: (s.area != slot.area, s.area, s.floor, s.slot_code))
    return [{"id": s.id, "code": s.slot_code, "floor": s.floor, "area_name": s.area} for s in rows[:limit]]


# ------------------------------------------------------------------ pricing
def price(rate: float, start: datetime, end: datetime, voucher: Voucher | None = None) -> dict:
    hours = round((end - start).total_seconds() / 3600, 2)
    fee = round(rate * hours, 2)
    discount = 0.0
    if voucher is not None:
        discount = fee * voucher.discount_value / 100 if voucher.discount_type == DiscountType.percent \
            else min(voucher.discount_value, fee)
    discount = round(min(discount, fee), 2)
    return {"hours": hours, "fee": fee, "discount": discount, "total": round(fee - discount, 2)}


def find_voucher(db: Session, code: str | None, vehicle_type: VehicleType, at: datetime) -> Voucher | None:
    if not code:
        return None
    v = db.scalar(select(Voucher).where(func.lower(Voucher.code) == code.strip().lower()))
    ok = (v is not None and v.is_active and v.valid_from <= at <= v.valid_to
          and (v.vehicle_type is None or v.vehicle_type == vehicle_type))
    if not ok:
        raise HTTPException(status_code=422, detail="This voucher code is not valid for that booking.")
    return v


# ------------------------------------------------------------------ vehicles
def normalize_plate(plate: str) -> str:
    return " ".join(plate.upper().split())


def ensure_vehicle(db: Session, user: User, plate: str, slot: Slot | None = None,
                   vehicle_type: VehicleType | None = None) -> Vehicle:
    """Return the driver's vehicle with this plate, registering it on first use."""
    plate = normalize_plate(plate)
    if len(plate) < 2:
        raise HTTPException(status_code=422, detail="Vehicle plate is required.")
    v = db.scalar(select(Vehicle).where(Vehicle.plate_number == plate))
    if v is not None:
        if v.owner_id != user.id:
            raise HTTPException(status_code=409, detail="This plate number is registered to another account.")
        return v
    vtype = vehicle_type or (DEFAULT_VEHICLE_FOR_SLOT[slot.slot_type] if slot else VehicleType.car)
    v = Vehicle(owner_id=user.id, plate_number=plate, vehicle_type=vtype)
    db.add(v)
    db.flush()
    return v


# ------------------------------------------------------------------ create a booking
def validate_window(start: datetime, end: datetime) -> None:
    if start <= now_local():
        raise HTTPException(status_code=422, detail="Booking start time must be in the future.")
    if end <= start:
        raise HTTPException(status_code=422, detail="Booking end time must be after its start time.")
    if end - start > timedelta(hours=MAX_HOURS):
        raise HTTPException(status_code=422, detail=f"A booking can be at most {MAX_HOURS} hours long.")


def conflict_error(db: Session, slot: Slot, start: datetime, end: datetime) -> HTTPException:
    other = find_conflict(db, slot.id, start, end)
    return HTTPException(status_code=409, detail={
        "message": "This slot is already booked for part or all of that time window.",
        "conflict": {"start_at": local_iso(other.start_time), "end_at": local_iso(other.end_time)} if other else None,
        "alternatives": alternative_slots(db, slot, start, end),
    })


def create_booking(db: Session, user: User, slot_id: int, plate: str, start: datetime, end: datetime,
                   voucher_code: str | None = None, vehicle_type: VehicleType | None = None) -> Booking:
    """Create a Pending booking (+ a Pending pre-payment). Commits. Raises HTTPException on any rule."""
    validate_window(start, end)
    # Lock the slot row so two drivers cannot take the same time at once (MySQL/TiDB).
    slot = db.scalar(select(Slot).where(Slot.id == slot_id).with_for_update())
    if slot is None or slot.status != SlotStatus.active:
        raise HTTPException(status_code=404, detail="Active parking slot not found.")

    vehicle = ensure_vehicle(db, user, plate, slot, vehicle_type)
    if vehicle.vehicle_type not in SLOT_ACCEPTS[slot.slot_type]:
        raise HTTPException(status_code=422, detail=(
            f"{slot.slot_code} is a {slot.slot_type.value} slot; a {vehicle.vehicle_type.value} "
            f"({vehicle.plate_number}) cannot use it."))
    if find_conflict(db, slot.id, start, end):
        db.rollback()
        raise conflict_error(db, slot, start, end)
    clash = db.scalars(select(Booking).where(
        Booking.vehicle_id == vehicle.id, Booking.status != BookingStatus.cancelled,
        Booking.start_time < end, Booking.end_time > start)).first()
    if clash:
        db.rollback()
        raise HTTPException(status_code=409, detail=(
            f"{vehicle.plate_number} already has a booking from {clash.start_time:%d %b %H:%M} "
            f"to {clash.end_time:%d %b %H:%M}."))

    voucher = find_voucher(db, voucher_code, vehicle.vehicle_type, start)
    rate = hourly_rate(db, vehicle.vehicle_type, slot.slot_type)
    p = price(rate, start, end, voucher)
    booking = Booking(
        user_id=user.id, vehicle_id=vehicle.id, slot_id=slot.id, start_time=start, end_time=end,
        status=BookingStatus.pending, hourly_rate=rate, duration_hours=p["hours"], estimated_fee=p["fee"],
        voucher_id=voucher.id if voucher else None, discount_amount=p["discount"], total_amount=p["total"])
    db.add(booking)
    db.flush()
    db.add(Payment(user_id=user.id, booking_id=booking.id, amount=p["total"], method=PaymentMethod.online,
                   status=PaymentStatus.pending, transaction_id=f"PL-{uuid.uuid4().hex[:16].upper()}"))
    db.commit()
    db.refresh(booking)
    return booking


def pay_booking(db: Session, booking: Booking) -> Booking:
    """DEMO pre-payment: marks the pending payment Paid and the booking Confirmed.
    The Payments teammate replaces the body of this function with the SSLCommerz callback."""
    if booking.status == BookingStatus.cancelled:
        raise HTTPException(status_code=409, detail="This booking is cancelled.")
    pay = db.scalars(select(Payment).where(Payment.booking_id == booking.id,
                                           Payment.status == PaymentStatus.pending)).first()
    if pay is None:
        if db.scalar(select(Payment.id).where(Payment.booking_id == booking.id, Payment.status == PaymentStatus.paid)):
            raise HTTPException(status_code=409, detail="This booking is already paid.")
        pay = Payment(user_id=booking.user_id, booking_id=booking.id, amount=booking.total_amount,
                      method=PaymentMethod.online, transaction_id=f"PL-{uuid.uuid4().hex[:16].upper()}")
        db.add(pay)
    from datetime import timezone
    pay.amount = booking.total_amount
    pay.status = PaymentStatus.paid
    pay.paid_at = datetime.now(timezone.utc)
    booking.status = BookingStatus.confirmed
    db.commit()
    db.refresh(booking)
    return booking

"""Demo data for the Vehicle Parking History module. Safe to re-run.

    alembic upgrade head
    python seed.py            # base data (users, slots, rates, ...)
    python seed_history.py    # past bookings, sessions, fines, payments

DEV ONLY.
"""
from datetime import datetime, timedelta

from sqlalchemy import select

import app.models  # noqa: F401
from app.core.database import SessionLocal
from app.models import (
    Booking, BookingStatus, Gate, ParkingSession, Payment, PaymentMethod,
    PaymentStatus, SessionStatus, Slot, User, Vehicle, VehicleType,
    Violation, ViolationStatus,
)

MARKER_PLATE = "DHAKA-METRO-HA-22-5678"  # the 2nd demo vehicle doubles as the "already seeded" marker


def _h(days_ago: int, hour: int) -> datetime:
    d = datetime.now() - timedelta(days=days_ago)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0)


def seed_history():
    with SessionLocal() as db:
        driver = db.scalar(select(User).where(User.email == "driver@parkinglagbe.com"))
        gate = db.scalar(select(Gate).where(Gate.name == "Gate A"))
        slots = {s.slot_code: s for s in db.scalars(select(Slot)).all()}
        car = db.scalar(select(Vehicle).where(Vehicle.owner_id == driver.id, Vehicle.vehicle_type == VehicleType.car)) if driver else None
        if not (driver and gate and slots and car):
            raise SystemExit("Run `python seed.py` first.")
        if db.scalar(select(Vehicle).where(Vehicle.plate_number == MARKER_PLATE)):
            print("History demo data already present.")
            return

        bike = Vehicle(owner_id=driver.id, plate_number=MARKER_PLATE, vehicle_type=VehicleType.bike)
        db.add(bike)
        db.flush()

        txn = iter(range(1, 1000))

        def booking(vehicle, slot_code, start, hours, rate, *, status=BookingStatus.confirmed,
                    discount=0.0, refund=0.0, pay=PaymentStatus.paid, method=PaymentMethod.online):
            fee = rate * hours
            total = fee - discount
            b = Booking(user_id=driver.id, vehicle_id=vehicle.id, slot_id=slots[slot_code].id,
                        start_time=start, end_time=start + timedelta(hours=hours), status=status,
                        hourly_rate=rate, duration_hours=hours, estimated_fee=fee,
                        discount_amount=discount, total_amount=total, refund_amount=refund,
                        created_at=start - timedelta(days=1),
                        cancelled_at=(start - timedelta(hours=3)) if status == BookingStatus.cancelled else None)
            db.add(b)
            db.flush()
            db.add(Payment(user_id=driver.id, booking_id=b.id, amount=total, method=method, status=pay,
                           transaction_id=f"DEMO-HIST-{next(txn):04d}", created_at=b.created_at,
                           paid_at=b.created_at if pay in (PaymentStatus.paid, PaymentStatus.refunded) else None))
            return b

        def stay(b, vehicle, extra_minutes=0, fine_status=None, waive_reason=None):
            """Entry on time, exit `extra_minutes` after the booked end (overstay if > 0)."""
            s = ParkingSession(booking_id=b.id, vehicle_id=vehicle.id, slot_id=b.slot_id,
                               entry_time=b.start_time, exit_time=b.end_time + timedelta(minutes=extra_minutes),
                               entry_gate_id=gate.id, exit_gate_id=gate.id,
                               status=SessionStatus.completed, is_overstay=extra_minutes > 0)
            db.add(s)
            db.flush()
            if extra_minutes > 0:
                fine = round(extra_minutes / 60 * 100, 2)  # overstay_fine_rate = 100/h in seed.py
                v = Violation(session_id=s.id, vehicle_id=vehicle.id, overstay_minutes=extra_minutes,
                              fine_amount=fine, status=fine_status, waive_reason=waive_reason,
                              created_at=s.exit_time)
                db.add(v)
                db.flush()
                if fine_status == ViolationStatus.paid:
                    db.add(Payment(user_id=driver.id, violation_id=v.id, amount=fine,
                                   method=PaymentMethod.cash, status=PaymentStatus.paid,
                                   transaction_id=f"DEMO-HIST-{next(txn):04d}",
                                   created_at=s.exit_time, paid_at=s.exit_time + timedelta(minutes=10)))

        # ----- Car (Car slots, 50 BDT/h) -----
        stay(booking(car, "D-101", _h(150, 10), 3, 50), car)
        stay(booking(car, "G-201", _h(95, 18), 2, 50, discount=10), car)
        stay(booking(car, "D-101", _h(60, 9), 2, 50), car, extra_minutes=45,
             fine_status=ViolationStatus.paid)                                      # overstay, fine paid
        stay(booking(car, "K-101", _h(33, 15), 4, 50, method=PaymentMethod.card), car, extra_minutes=90,
             fine_status=ViolationStatus.pending)                                   # overstay, fine unpaid
        booking(car, "D-101", _h(20, 11), 2, 50, status=BookingStatus.cancelled,
                refund=100, pay=PaymentStatus.refunded)                             # cancelled, full refund
        stay(booking(car, "G-201", _h(8, 13), 1, 50), car, extra_minutes=20,
             fine_status=ViolationStatus.waived, waive_reason="Gate system delay")  # fine waived by host

        # ----- Bike (Bike slot K-102, 20 BDT/h) -----
        stay(booking(bike, "K-102", _h(45, 8), 2, 20, method=PaymentMethod.cash), bike)
        stay(booking(bike, "K-102", _h(12, 17), 3, 20), bike)

        db.commit()
    print("History demo data inserted (car: 6 bookings, bike: 2 bookings).")


if __name__ == "__main__":
    seed_history()

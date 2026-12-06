"""Demo data for the Booking Modification & Cancellation module. Safe to re-run.

    alembic upgrade head
    python seed.py
    python seed_bookings.py

DEV ONLY. Creates upcoming bookings for the demo driver in different situations
(inside refund period, outside it, unpaid/pending, already started, cancelled) and one
booking of another driver that sits right next to one of them, so you can see a
slot-conflict error when extending the time.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

import app.models  # noqa: F401
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models import (
    Booking, BookingStatus, Gate, ParkingSession, Payment, PaymentMethod, PaymentStatus,
    Role, SessionStatus, Slot, User, Vehicle, VehicleType,
)

OTHER_EMAIL = "other.driver@parkinglagbe.com"


def _day(days: int, hour: int) -> datetime:
    return (datetime.now() + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)


def seed_bookings():
    with SessionLocal() as db:
        driver = db.scalar(select(User).where(User.email == "driver@parkinglagbe.com"))
        gate = db.scalar(select(Gate).where(Gate.name == "Gate A"))
        slots = {s.slot_code: s for s in db.scalars(select(Slot)).all()}
        car = db.scalar(select(Vehicle).where(Vehicle.owner_id == driver.id, Vehicle.vehicle_type == VehicleType.car)) if driver else None
        if not (driver and gate and slots and car):
            raise SystemExit("Run `python seed.py` first.")
        if db.scalar(select(User).where(User.email == OTHER_EMAIL)):
            print("Booking demo data already present.")
            return

        other = User(name="Other Driver", email=OTHER_EMAIL, phone="01700000009",
                     password_hash=hash_password("Driver@1234"), role=Role.driver)
        db.add(other)
        db.flush()
        other_car = Vehicle(owner_id=other.id, plate_number="DHAKA-METRO-KA-33-9999", vehicle_type=VehicleType.car)
        db.add(other_car)
        db.flush()

        utc_now = datetime.now(timezone.utc)
        n = iter(range(1, 100))

        def make(user, vehicle, code, start, hours, rate, *, created_ago: timedelta,
                 status=BookingStatus.confirmed, pay=PaymentStatus.paid, refund=0.0):
            total = rate * hours
            created = utc_now - created_ago
            b = Booking(user_id=user.id, vehicle_id=vehicle.id, slot_id=slots[code].id,
                        start_time=start, end_time=start + timedelta(hours=hours), status=status,
                        hourly_rate=rate, duration_hours=hours, estimated_fee=total,
                        discount_amount=0, total_amount=total, refund_amount=refund,
                        created_at=created,
                        cancelled_at=(utc_now - timedelta(hours=1)) if status == BookingStatus.cancelled else None)
            db.add(b)
            db.flush()
            if pay is not None:
                db.add(Payment(user_id=user.id, booking_id=b.id, amount=total, method=PaymentMethod.online,
                               status=pay, transaction_id=f"DEMO-BKG-{next(n):04d}", created_at=created,
                               paid_at=created if pay in (PaymentStatus.paid, PaymentStatus.refunded) else None))
            return b

        # 1. Booked 10 minutes ago, paid  -> INSIDE refund period (full refund on cancel)
        make(driver, car, "G-201", _day(2, 10), 2, 50, created_ago=timedelta(minutes=10))
        # 2. Booked 3 days ago, paid      -> OUTSIDE refund period (no refund on cancel)
        make(driver, car, "K-101", _day(3, 16), 3, 50, created_ago=timedelta(days=3))
        # 3. Pending, payment not completed yet
        make(driver, car, "G-201", _day(4, 9), 1, 50, created_ago=timedelta(minutes=2),
             status=BookingStatus.pending, pay=PaymentStatus.pending)
        # 4. Already started (car is inside): cannot be changed or cancelled
        started = make(driver, car, "D-101", datetime.now() - timedelta(hours=1), 2, 50,
                       created_ago=timedelta(days=1))
        db.add(ParkingSession(booking_id=started.id, vehicle_id=car.id, slot_id=started.slot_id,
                              entry_time=started.start_time, entry_gate_id=gate.id,
                              status=SessionStatus.active))
        # 5. Already cancelled earlier (full refund)
        make(driver, car, "K-101", _day(5, 12), 2, 50, created_ago=timedelta(hours=5),
             status=BookingStatus.cancelled, pay=PaymentStatus.refunded, refund=100)
        # 6. Another driver books G-201 right AFTER booking #1 (12:00-14:00):
        #    try extending booking #1's end time past 12:00 -> conflict error.
        make(other, other_car, "G-201", _day(2, 12), 2, 50, created_ago=timedelta(days=1))

        db.commit()
    print("Booking demo data inserted (5 bookings for the demo driver + 1 for another driver).")


if __name__ == "__main__":
    seed_bookings()

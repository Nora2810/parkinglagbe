"""Insert demo data. Safe to run more than once.

    alembic upgrade head     # create/upgrade the tables first
    python seed.py

DEV ONLY: these demo passwords must not be used in production.
"""
from datetime import datetime, timedelta

from sqlalchemy import inspect, select

import app.models  # noqa: F401
from app.core.database import SessionLocal, engine
from app.core.security import hash_password
from app.models import (
    Booking,
    BookingStatus,
    DiscountType,
    Gate,
    Rate,
    Role,
    Slot,
    SlotStatus,
    SlotType,
    SystemSetting,
    User,
    Vehicle,
    VehicleType,
    Voucher,
)

DEMO_USERS = [
    ("Host Admin", "host@parkinglagbe.com", "01700000001", "Host@1234", Role.host, None),
    ("Gate A Attendant", "attendant@parkinglagbe.com", "01700000002", "Attendant@1234", Role.attendant, "Gate A"),
    ("Demo Driver", "driver@parkinglagbe.com", "01700000003", "Driver@1234", Role.driver, None),
]

# (vehicle type, slot type) -> hourly rate in BDT
BASE_RATE = {
    VehicleType.bike: 20,
    VehicleType.car: 50,
    VehicleType.electric: 60,
    VehicleType.handicap: 30,
}
SLOT_EXTRA = {SlotType.standard: 0, SlotType.electric: 10, SlotType.handicap: 0}

DEMO_SLOTS = [
    # code, area, floor, road, building, type, status, lat, lng
    ("D-101", "Dhanmondi", "B2", "06", "Shubastu, House 12", SlotType.car, SlotStatus.active, 23.7461, 90.3742),
    ("D-102", "Dhanmondi", "B2", "06", "Shubastu, House 12", SlotType.electric, SlotStatus.active, 23.7461, 90.3742),
    ("D-103", "Dhanmondi", "B1", "06", "Shubastu, House 12", SlotType.handicap, SlotStatus.active, 23.7461, 90.3742),
    ("G-201", "Gulshan", "1", "11", "Orchid Plaza", SlotType.car, SlotStatus.active, 23.7925, 90.4078),
    ("G-202", "Gulshan", "1", "11", "Orchid Plaza", SlotType.car, SlotStatus.maintenance, 23.7925, 90.4078),
    # areas around Dhanmondi (within ~3 km) so the "nearby" fallback of Auto-Assign can be shown
    ("K-101", "Kalabagan", "G", "1", "House 8", SlotType.car, SlotStatus.active, 23.7495, 90.3835),
    ("K-102", "Kalabagan", "G", "1", "House 8", SlotType.bike, SlotStatus.active, 23.7495, 90.3835),
    ("L-101", "Lalmatia", "1", "5", "House 22", SlotType.car, SlotStatus.active, 23.7560, 90.3685),
    ("L-102", "Lalmatia", "1", "5", "House 22", SlotType.electric, SlotStatus.active, 23.7560, 90.3685),
    ("M-101", "Mohammadpur", "G", "3", "House 14", SlotType.car, SlotStatus.active, 23.7640, 90.3590),
    ("M-102", "Mohammadpur", "2", "3", "House 14", SlotType.car, SlotStatus.active, 23.7640, 90.3590),
]


def seed():
    if "users" not in inspect(engine).get_table_names():
        raise SystemExit("Tables not found. Run `alembic upgrade head` first.")

    with SessionLocal() as db:
        # Gates
        for name in ("Gate A", "Gate B"):
            if not db.scalar(select(Gate).where(Gate.name == name)):
                db.add(Gate(name=name))
        db.flush()

        # Users
        for name, email, phone, pw, role, gate_name in DEMO_USERS:
            if db.scalar(select(User).where(User.email == email)):
                continue
            gate = db.scalar(select(Gate).where(Gate.name == gate_name)) if gate_name else None
            db.add(User(name=name, email=email, phone=phone,
                        password_hash=hash_password(pw), role=role,
                        gate_id=gate.id if gate else None))

        # Rates
        for vt, base in BASE_RATE.items():
            for st, extra in SLOT_EXTRA.items():
                exists = db.scalar(select(Rate).where(Rate.vehicle_type == vt, Rate.slot_type == st))
                if not exists:
                    db.add(Rate(vehicle_type=vt, slot_type=st, hourly_rate=base + extra))

        # Settings
        for key, value in {"overstay_fine_rate": "100", "refund_period_minutes": "60"}.items():
            if not db.get(SystemSetting, key):
                db.add(SystemSetting(key=key, value=value))

        # Slots (old "standard" slots from earlier versions become "car" slots)
        for old in db.scalars(select(Slot).where(Slot.slot_type == SlotType.standard)):
            old.slot_type = SlotType.car
        for code, area, floor, road, bldg, st, status, lat, lng in DEMO_SLOTS:
            if not db.scalar(select(Slot).where(Slot.slot_code == code)):
                db.add(Slot(slot_code=code, area=area, floor=floor, road_no=road,
                            building_name=bldg, slot_type=st, status=status,
                            latitude=lat, longitude=lng))
        db.flush()

        # Demo vehicle for the demo driver
        driver = db.scalar(select(User).where(User.email == "driver@parkinglagbe.com"))
        plate = "DHAKA-METRO-GA-11-1234"
        vehicle = db.scalar(select(Vehicle).where(Vehicle.plate_number == plate))
        if not vehicle:
            vehicle = Vehicle(owner_id=driver.id, plate_number=plate, vehicle_type=VehicleType.car)
            db.add(vehicle)

        # Demo voucher
        voucher = db.scalar(select(Voucher).where(Voucher.code == "WELCOME10"))
        if not voucher:
            voucher = Voucher(code="WELCOME10", discount_type=DiscountType.percent,
                              discount_value=10, valid_from=datetime(2026, 1, 1),
                              valid_to=datetime(2027, 12, 31), is_active=True)
            db.add(voucher)
        db.flush()

        # Demo booking (tomorrow, 2 hours, D-101, with the voucher)
        slot = db.scalar(select(Slot).where(Slot.slot_code == "D-101"))
        if not db.scalar(select(Booking).where(Booking.user_id == driver.id)):
            start = (datetime.now() + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)
            rate = 50.0  # Car on a Standard slot
            fee = rate * 2
            discount = fee * 0.10
            db.add(Booking(user_id=driver.id, vehicle_id=vehicle.id, slot_id=slot.id,
                           start_time=start, end_time=start + timedelta(hours=2),
                           status=BookingStatus.confirmed, hourly_rate=rate,
                           duration_hours=2, estimated_fee=fee, voucher_id=voucher.id,
                           discount_amount=discount, total_amount=fee - discount))
        db.commit()
    print("Seed complete.")


if __name__ == "__main__":
    seed()

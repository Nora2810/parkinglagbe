"""Seed local demo parking data and accounts using direct MySQL queries."""

from datetime import datetime, time, timedelta, timezone

from backend.app.database import get_db, init_db, utcnow
from backend.app.members.member_1 import ensure_member_1_schema, plate_key
from backend.app.members.member_2 import ensure_member_2_schema
from backend.app.security import hash_password


DEMO_AREAS = (
    ("Dhanmondi", "Shubastu, House 12", 23.7461, 90.3742),
    ("Gulshan", "Orchid Plaza", 23.7925, 90.4078),
    # Areas around Dhanmondi (within ~3 km) so the "nearby" part of
    # auto-assign (Member 2, Module 2 F2) has something to show.
    ("Kalabagan", "Lake Circus Road", 23.7495, 90.3835),
    ("Lalmatia", "Block D", 23.7560, 90.3685),
    ("Mohammadpur", "Asad Avenue", 23.7640, 90.3590),
)

DEMO_SLOTS = (
    # code, area, floor, type, status, road no., house/building
    ("D-101", "Dhanmondi", "B2", "Car", "active", "06", "Shubastu, House 12"),
    ("D-102", "Dhanmondi", "B2", "Electric", "active", "06", "Shubastu, House 12"),
    ("D-103", "Dhanmondi", "B1", "Handicap", "active", "06", "Shubastu, House 12"),
    ("G-201", "Gulshan", "1", "Car", "active", "11", "Orchid Plaza"),
    ("G-202", "Gulshan", "1", "Car", "maintenance", "11", "Orchid Plaza"),
    ("K-101", "Kalabagan", "G", "Car", "active", "1", "House 8"),
    ("K-102", "Kalabagan", "G", "Bike", "active", "1", "House 8"),
    ("L-101", "Lalmatia", "1", "Car", "active", "5", "House 22"),
    ("L-102", "Lalmatia", "1", "Electric", "active", "5", "House 22"),
    ("M-101", "Mohammadpur", "G", "Car", "active", "3", "House 14"),
    ("M-102", "Mohammadpur", "2", "Car", "active", "3", "House 14"),
)

# DEV ONLY: registration creates drivers only, so the demo host is seeded here.
DEMO_HOST = ("Host Admin", "host@parkinglagbe.com", "01700000001", "Host@12345")
# DEV ONLY: the single system admin. Sign-up can never create an admin, so it is seeded here.
SYSTEM_ADMIN = ("System Admin", "admin@parkinglagbe.com", "01700000000", "Admin@12345")

# Local-only driver accounts and bookings for Member 3's conflict/time flow.
DHAKA = timezone(timedelta(hours=6), name="Asia/Dhaka")
DEMO_DRIVER = ("Member 3 Demo Driver", "demo.member3@example.com", "01700000002", "DemoDriver!2026")
DEMO_VEHICLE_PLATE = "DHAKA METRO M3-01"
DEMO_BOOKING_OWNER = ("Member 3 Demo Booking Owner", "demo.booking.owner@example.com",
                      "01700000003", "DemoOwner!2026")
DEMO_BOOKINGS = (("M3DEMO-01", 10, 11), ("M3DEMO-02", 14, 15))


def _upsert_demo_driver(cursor, user: tuple[str, str, str, str], now) -> int:
    name, email, phone, password = user
    cursor.execute("""
        INSERT INTO users
            (full_name, email, phone, password_hash, account_role, is_active, created_at)
        VALUES (%s, %s, %s, %s, 'driver', TRUE, %s)
        ON DUPLICATE KEY UPDATE
            full_name = VALUES(full_name), phone = VALUES(phone),
            password_hash = VALUES(password_hash), account_role = 'driver',
            is_active = TRUE
    """, (name, email, phone, hash_password(password), now))
    cursor.execute("SELECT id FROM users WHERE email = %s", (email,))
    return int(cursor.fetchone()["id"])


def _demo_utc_datetime(day, hour: int) -> datetime:
    local_value = datetime.combine(day, time(hour=hour), tzinfo=DHAKA)
    return local_value.astimezone(timezone.utc).replace(tzinfo=None)


def seed() -> None:
    init_db()
    ensure_member_2_schema()
    ensure_member_1_schema()  # vehicles, default hourly rates, pre-booking fees
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        now = utcnow()
        for name, address, latitude, longitude in DEMO_AREAS:
            cursor.execute("""
                INSERT IGNORE INTO parking_areas
                    (name, address, latitude, longitude, is_active, created_at)
                VALUES (%s, %s, %s, %s, TRUE, %s)
            """, (name, address, latitude, longitude, now))
        cursor.execute("SELECT id, name FROM parking_areas")
        areas = {row["name"]: row["id"] for row in cursor.fetchall()}

        for code, area_name, floor, slot_type, status, road_no, building in DEMO_SLOTS:
            cursor.execute("""
                INSERT IGNORE INTO slots
                    (code, area_id, floor, slot_type, status, road_no, building_name,
                     created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (code, areas[area_name], floor, slot_type, status, road_no, building, now, now))

        name, email, phone, password = DEMO_HOST
        cursor.execute("""
            INSERT IGNORE INTO users
                (full_name, email, phone, password_hash, account_role, created_at)
            VALUES (%s, %s, %s, %s, 'host', %s)
        """, (name, email, phone, hash_password(password), now))

        cursor.execute("SELECT id FROM users WHERE email = %s", (DEMO_HOST[1],))
        demo_host = cursor.fetchone()
        if demo_host:
            codes = [slot[0] for slot in DEMO_SLOTS]
            marks = ", ".join(["%s"] * len(codes))
            cursor.execute(f"UPDATE slots SET host_id = %s WHERE host_id IS NULL AND code IN ({marks})",
                           (demo_host["id"], *codes))

        name, email, phone, password = SYSTEM_ADMIN
        cursor.execute("""
            INSERT IGNORE INTO users
                (full_name, email, phone, password_hash, account_role, created_at)
            VALUES (%s, %s, %s, %s, 'admin', %s)
        """, (name, email, phone, hash_password(password), now))

        driver_id = _upsert_demo_driver(cursor, DEMO_DRIVER, now)
        owner_id = _upsert_demo_driver(cursor, DEMO_BOOKING_OWNER, now)
        cursor.execute("""
            INSERT IGNORE INTO vehicles
                (user_id, plate, plate_key, vehicle_type, created_at, updated_at)
            VALUES (%s, %s, %s, 'Car', %s, %s)
        """, (driver_id, DEMO_VEHICLE_PLATE, plate_key(DEMO_VEHICLE_PLATE), now, now))
        cursor.execute("SELECT id, status FROM slots WHERE code = %s", ("D-101",))
        demo_slot = cursor.fetchone()
        if demo_slot is None or demo_slot["status"] != "active":
            raise RuntimeError("Demo slot D-101 is missing or inactive.")

        # Replace only these reserved demo bookings when seed.py is run again.
        cursor.execute("DELETE FROM bookings WHERE vehicle_plate IN (%s, %s)",
                       (DEMO_BOOKINGS[0][0], DEMO_BOOKINGS[1][0]))
        tomorrow = datetime.now(DHAKA).date() + timedelta(days=1)
        for plate, start_hour, end_hour in DEMO_BOOKINGS:
            start_at = _demo_utc_datetime(tomorrow, start_hour)
            end_at = _demo_utc_datetime(tomorrow, end_hour)
            cursor.execute("""
                INSERT INTO bookings
                    (slot_id, vehicle_plate, start_at, end_at, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, 'pending', %s, %s)
            """, (demo_slot["id"], plate, start_at, end_at, now, now))
            cursor.execute("""
                INSERT INTO booking_owners (booking_id, user_id) VALUES (%s, %s)
            """, (cursor.lastrowid, owner_id))

        db.commit()
        print("Seed complete. Member 3 demo data is ready.")
        print(f"Demo driver: {DEMO_DRIVER[1]} / {DEMO_DRIVER[3]}")
        print(f"Registered demo vehicle: {DEMO_VEHICLE_PLATE} (Car)")
        print(f"Slot D-101: tomorrow ({tomorrow}, Dhaka time) has demo bookings 10-11 AM and 2-3 PM.")
        print("Try a conflict at 10:30-11:30 AM or a free booking at 12-1 PM.")
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


if __name__ == "__main__":
    seed()

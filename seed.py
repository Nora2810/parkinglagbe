"""Add sample parking areas and slots using direct MySQL queries."""

from backend.app.database import get_db, init_db, utcnow
from backend.app.members.member_1 import ensure_member_1_schema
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

        db.commit()
        print("Seed complete.")
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


if __name__ == "__main__":
    seed()

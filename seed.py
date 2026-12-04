"""Add sample parking areas and slots using direct MySQL queries."""

from backend.app.database import get_db, init_db, utcnow


DEMO_AREAS = (
    ("Dhanmondi", "Shubastu, House 12", 23.7461, 90.3742),
    ("Gulshan", "Orchid Plaza", 23.7925, 90.4078),
)

DEMO_SLOTS = (
    ("D-101", "Dhanmondi", "B2", "Car", "active"),
    ("D-102", "Dhanmondi", "B2", "Electric", "active"),
    ("D-103", "Dhanmondi", "B1", "Handicap", "active"),
    ("G-201", "Gulshan", "1", "Car", "active"),
    ("G-202", "Gulshan", "1", "Car", "maintenance"),
)


def seed() -> None:
    init_db()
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

        for code, area_name, floor, slot_type, status in DEMO_SLOTS:
            cursor.execute("""
                INSERT IGNORE INTO slots
                    (code, area_id, floor, slot_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (code, areas[area_name], floor, slot_type, status, now, now))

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

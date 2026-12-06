"""Seed local-only accounts and bookings for Member 3's availability demo.

Run from the repository root after configuring backend/.env:
    python seed_member3_demo.py

The script first runs the shared seed.py setup, then refreshes only bookings
using the reserved M3DEMO plates below. It does not clear regular user data.
"""

from datetime import datetime, time, timedelta, timezone

from backend.app.database import get_db, utcnow
from backend.app.security import hash_password
from seed import seed as seed_shared_project_data


DHAKA = timezone(timedelta(hours=6), name="Asia/Dhaka")

DEMO_DRIVER = {
    "full_name": "Member 3 Demo Driver",
    "email": "demo.member3@example.com",
    "phone": "01700000002",
    "password": "DemoDriver!2026",
}
DEMO_BOOKING_OWNER = {
    "full_name": "Member 3 Demo Booking Owner",
    "email": "demo.booking.owner@example.com",
    "phone": "01700000003",
    "password": "DemoOwner!2026",
}

DEMO_BOOKINGS = (
    # plate, start hour, end hour; these surround the suggested demo windows
    ("M3DEMO-01", 10, 11),
    ("M3DEMO-02", 14, 15),
)


def _db_datetime(day, hour: int) -> datetime:
    local_value = datetime.combine(day, time(hour=hour), tzinfo=DHAKA)
    return local_value.astimezone(timezone.utc).replace(tzinfo=None)


def _upsert_demo_user(cursor, user: dict, now: datetime) -> int:
    cursor.execute("""
        INSERT INTO users
            (full_name, email, phone, password_hash, account_role, is_active, created_at)
        VALUES (%s, %s, %s, %s, 'driver', TRUE, %s)
        ON DUPLICATE KEY UPDATE
            full_name = VALUES(full_name), phone = VALUES(phone),
            password_hash = VALUES(password_hash), account_role = 'driver',
            is_active = TRUE
    """, (user["full_name"], user["email"], user["phone"],
          hash_password(user["password"]), now))
    cursor.execute("SELECT id FROM users WHERE email = %s", (user["email"],))
    return int(cursor.fetchone()["id"])


def seed_member3_demo() -> None:
    # This creates the base parking areas/slots and ensures Member 1/2 schemas.
    seed_shared_project_data()

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        now = utcnow()
        _upsert_demo_user(cursor, DEMO_DRIVER, now)
        owner_id = _upsert_demo_user(cursor, DEMO_BOOKING_OWNER, now)

        cursor.execute("SELECT id, status FROM slots WHERE code = %s", ("D-101",))
        slot = cursor.fetchone()
        if slot is None or slot["status"] != "active":
            raise RuntimeError("Demo slot D-101 is missing or inactive.")

        # Only remove the two reserved demo rows so repeated runs refresh them.
        cursor.execute("DELETE FROM bookings WHERE vehicle_plate IN (%s, %s)",
                       (DEMO_BOOKINGS[0][0], DEMO_BOOKINGS[1][0]))

        tomorrow = datetime.now(DHAKA).date() + timedelta(days=1)
        for plate, start_hour, end_hour in DEMO_BOOKINGS:
            start_at = _db_datetime(tomorrow, start_hour)
            end_at = _db_datetime(tomorrow, end_hour)
            cursor.execute("""
                INSERT INTO bookings
                    (slot_id, vehicle_plate, start_at, end_at, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, 'pending', %s, %s)
            """, (slot["id"], plate, start_at, end_at, now, now))
            booking_id = cursor.lastrowid
            cursor.execute("""
                INSERT INTO booking_owners (booking_id, user_id) VALUES (%s, %s)
            """, (booking_id, owner_id))

        db.commit()
        print("Member 3 demo data is ready.")
        print(f"Sign in: {DEMO_DRIVER['email']} / {DEMO_DRIVER['password']}")
        print(f"Slot D-101: tomorrow ({tomorrow}, Dhaka time) has demo bookings 10-11 AM and 2-3 PM.")
        print("Try a conflict at 10:30-11:30 AM, a free booking at 12-1 PM,")
        print("or use another active Car slot to see the alternatives flow.")
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


if __name__ == "__main__":
    seed_member3_demo()

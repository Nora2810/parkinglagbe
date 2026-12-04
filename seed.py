"""Insert repeatable development data using direct MySQL queries."""

from datetime import datetime, timedelta

from backend.app.database import get_db, init_db, utcnow
from backend.app.security import hash_password


DEMO_USERS = (
    ("Host Admin", "host@parkinglagbe.com", "01700000001", "Host@1234", "host", None),
    ("Gate A Attendant", "attendant@parkinglagbe.com", "01700000002", "Attendant@1234", "attendant", "Gate A"),
    ("Demo Driver", "driver@parkinglagbe.com", "01700000003", "Driver@1234", "driver", None),
)

BASE_RATES = {"bike": 20, "car": 50, "electric": 60, "handicap": 30}
SLOT_EXTRAS = {"standard": 0, "electric": 10, "handicap": 0}

DEMO_SLOTS = (
    ("D-101", "Dhanmondi", "B2", "06", "Shubastu, House 12", "standard", "active", 23.7461, 90.3742),
    ("D-102", "Dhanmondi", "B2", "06", "Shubastu, House 12", "electric", "active", 23.7461, 90.3742),
    ("D-103", "Dhanmondi", "B1", "06", "Shubastu, House 12", "handicap", "active", 23.7461, 90.3742),
    ("G-201", "Gulshan", "1", "11", "Orchid Plaza", "standard", "active", 23.7925, 90.4078),
    ("G-202", "Gulshan", "1", "11", "Orchid Plaza", "standard", "maintenance", 23.7925, 90.4078),
)


def seed() -> None:
    init_db()
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        for gate_name in ("Gate A", "Gate B"):
            cursor.execute("INSERT IGNORE INTO gates (name) VALUES (%s)", (gate_name,))
        cursor.execute("SELECT id, name FROM gates")
        gates = {row["name"]: row["id"] for row in cursor.fetchall()}

        for name, email, phone, password, role, gate_name in DEMO_USERS:
            cursor.execute("""
                INSERT IGNORE INTO users
                    (name, email, phone, password_hash, role, gate_id, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (name, email, phone, hash_password(password), role,
                  gates.get(gate_name), utcnow()))

        for vehicle_type, base in BASE_RATES.items():
            for slot_type, extra in SLOT_EXTRAS.items():
                cursor.execute("""
                    INSERT IGNORE INTO rates (vehicle_type, slot_type, hourly_rate)
                    VALUES (%s, %s, %s)
                """, (vehicle_type, slot_type, base + extra))

        for key, value in (("overstay_fine_rate", "100"), ("refund_period_minutes", "60")):
            cursor.execute("INSERT IGNORE INTO system_settings (`key`, `value`) VALUES (%s, %s)", (key, value))

        for slot in DEMO_SLOTS:
            cursor.execute("""
                INSERT IGNORE INTO slots
                    (slot_code, area, floor, road_no, building_name, slot_type, status,
                     latitude, longitude, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (*slot, utcnow()))

        cursor.execute("SELECT id FROM users WHERE email = %s", ("driver@parkinglagbe.com",))
        driver = cursor.fetchone()
        cursor.execute("""
            INSERT IGNORE INTO vehicles (owner_id, plate_number, vehicle_type, created_at)
            VALUES (%s, %s, %s, %s)
        """, (driver["id"], "DHAKA-METRO-GA-11-1234", "car", utcnow()))

        cursor.execute("""
            INSERT IGNORE INTO vouchers
                (code, discount_type, discount_value, valid_from, valid_to, is_active)
            VALUES (%s, 'percent', 10, %s, %s, TRUE)
        """, ("WELCOME10", datetime(2026, 1, 1), datetime(2027, 12, 31)))

        cursor.execute("SELECT id FROM vehicles WHERE plate_number = %s", ("DHAKA-METRO-GA-11-1234",))
        vehicle = cursor.fetchone()
        cursor.execute("SELECT id FROM slots WHERE slot_code = %s", ("D-101",))
        slot = cursor.fetchone()
        cursor.execute("SELECT id FROM vouchers WHERE code = %s", ("WELCOME10",))
        voucher = cursor.fetchone()
        cursor.execute("SELECT id FROM bookings WHERE user_id = %s LIMIT 1", (driver["id"],))
        if cursor.fetchone() is None:
            start = (datetime.now() + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)
            fee = 100.0
            discount = 10.0
            cursor.execute("""
                INSERT INTO bookings
                    (user_id, vehicle_id, slot_id, start_time, end_time, status, hourly_rate,
                     duration_hours, estimated_fee, voucher_id, discount_amount, total_amount,
                     refund_amount, created_at)
                VALUES (%s, %s, %s, %s, %s, 'confirmed', 50, 2, %s, %s, %s, %s, 0, %s)
            """, (driver["id"], vehicle["id"], slot["id"], start,
                  start + timedelta(hours=2), fee, voucher["id"], discount, fee - discount, utcnow()))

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

"""Direct MySQL connections for the member API modules.

The shared schema is managed with the existing Alembic migrations at the
repository root. API features use mysql-connector directly.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote, urlsplit

import mysql.connector
from dotenv import load_dotenv

load_dotenv()


def _connection_settings() -> dict:
    """Read DATABASE_URL (or DB_* values) without an ORM connection layer."""
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url:
        return {
            "host": os.getenv("DB_HOST", "localhost"),
            "port": int(os.getenv("DB_PORT", "3306")),
            "user": os.getenv("DB_USER", "root"),
            "password": os.getenv("DB_PASSWORD", ""),
            "database": os.getenv("DB_NAME", "parkinglagbe"),
        }

    parsed = urlsplit(database_url)
    if parsed.scheme.split("+")[0] != "mysql":
        raise RuntimeError("The member API requires a MySQL DATABASE_URL.")
    config = {
        "host": parsed.hostname or "localhost",
        "port": parsed.port or 3306,
        "user": unquote(parsed.username or "root"),
        "password": unquote(parsed.password or ""),
        "database": parsed.path.lstrip("/"),
    }
    if config["host"].endswith("tidbcloud.com"):
        import certifi

        config.update(ssl_ca=certifi.where(), ssl_verify_cert=True)
    return config


def get_db():
    """Open a MySQL connection; callers must close it in a finally block."""
    return mysql.connector.connect(**_connection_settings())


def utcnow() -> datetime:
    """Return a naive UTC datetime for MySQL DATETIME columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Member feature SQL lives here so schema/query changes are visible in one place.
def dashboard_snapshot(floor: str | None, slot_type: str | None, area: str | None,
                       now: datetime) -> tuple[list[dict], set[int], list[dict]]:
    where = ["1 = 1"]
    params: list[Any] = []
    if floor:
        where.append("LOWER(floor) = LOWER(%s)")
        params.append(floor)
    if slot_type:
        where.append("slot_type = %s")
        params.append(slot_type)
    if area:
        where.append("LOWER(area) = LOWER(%s)")
        params.append(area)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(f"""
            SELECT id, slot_code AS code, area, floor, slot_type AS type, status,
                   road_no, building_name
            FROM slots WHERE {' AND '.join(where)} ORDER BY area, floor, slot_code
        """, tuple(params))
        slots = list(cursor.fetchall())
        cursor.execute("""
            SELECT slot_id FROM parking_sessions
            WHERE status = 'active' AND exit_time IS NULL
            UNION
            SELECT slot_id FROM bookings
            WHERE status IN ('pending', 'confirmed') AND start_time <= %s AND end_time > %s
        """, (now, now))
        occupied = {int(row["slot_id"]) for row in cursor.fetchall()}
        cursor.execute("SELECT DISTINCT floor, slot_type FROM slots ORDER BY floor, slot_type")
        options = list(cursor.fetchall())
        return slots, occupied, options
    finally:
        cursor.close()
        db.close()


def lock_active_slot(cursor, slot_id: int) -> dict | None:
    cursor.execute("""
        SELECT id, slot_code, area, floor, slot_type
        FROM slots WHERE id = %s AND status = 'active' FOR UPDATE
    """, (slot_id,))
    return cursor.fetchone()


def has_booking_or_session_conflict(cursor, slot_id: int, start_at: datetime,
                                    end_at: datetime, exclude_id: int | None = None) -> bool:
    sql = """SELECT id FROM bookings WHERE slot_id = %s
        AND status IN ('pending', 'confirmed') AND start_time < %s AND end_time > %s"""
    params: list[Any] = [slot_id, end_at, start_at]
    if exclude_id is not None:
        sql += " AND id <> %s"
        params.append(exclude_id)
    cursor.execute(sql + " LIMIT 1", tuple(params))
    if cursor.fetchone() is not None:
        return True
    cursor.execute("""
        SELECT id FROM parking_sessions
        WHERE slot_id = %s AND status = 'active' AND entry_time < %s
          AND (exit_time IS NULL OR exit_time > %s) LIMIT 1
    """, (slot_id, end_at, start_at))
    return cursor.fetchone() is not None


def alternative_slots(cursor, slot: dict, start_at: datetime, end_at: datetime) -> list[dict]:
    cursor.execute("""
        SELECT s.id, s.slot_code AS code, s.area, s.area AS area_name, s.floor
        FROM slots s
        WHERE s.slot_type = %s AND s.id <> %s AND s.status = 'active'
          AND NOT EXISTS (
            SELECT 1 FROM bookings b WHERE b.slot_id = s.id
              AND b.status IN ('pending', 'confirmed')
              AND b.start_time < %s AND b.end_time > %s
          )
          AND NOT EXISTS (
            SELECT 1 FROM parking_sessions p WHERE p.slot_id = s.id
              AND p.status = 'active' AND p.entry_time < %s
              AND (p.exit_time IS NULL OR p.exit_time > %s)
          )
        ORDER BY (s.area = %s) DESC, s.area, s.floor, s.slot_code
    """, (slot["slot_type"], slot["id"], end_at, start_at, end_at, start_at, slot["area"]))
    return list(cursor.fetchall())


def vehicle_by_plate(cursor, plate: str) -> dict | None:
    cursor.execute("SELECT id FROM vehicles WHERE UPPER(plate_number) = %s", (plate,))
    return cursor.fetchone()


def booking_rate(cursor, vehicle_id: int, slot_type: str) -> tuple[int, float] | None:
    cursor.execute("""
        SELECT v.owner_id, r.hourly_rate FROM vehicles v
        JOIN rates r ON r.vehicle_type = v.vehicle_type
        WHERE v.id = %s AND r.slot_type = %s
    """, (vehicle_id, slot_type))
    row = cursor.fetchone()
    return (int(row["owner_id"]), float(row["hourly_rate"])) if row else None


def insert_booking(cursor, user_id: int, vehicle_id: int, slot_id: int,
                   start_at: datetime, end_at: datetime, hourly_rate: float,
                   duration: float, fee: float, created_at: datetime) -> int:
    cursor.execute("""
        INSERT INTO bookings
          (user_id, vehicle_id, slot_id, start_time, end_time, status, hourly_rate,
           duration_hours, estimated_fee, discount_amount, total_amount, refund_amount, created_at)
        VALUES (%s, %s, %s, %s, %s, 'pending', %s, %s, %s, 0, %s, 0, %s)
    """, (user_id, vehicle_id, slot_id, start_at, end_at, hourly_rate, duration, fee, fee, created_at))
    return int(cursor.lastrowid)


def booking_for_update(cursor, booking_id: int) -> dict | None:
    cursor.execute("""
        SELECT b.id, b.slot_id, b.vehicle_id, b.start_time, b.status,
               v.plate_number, s.slot_code, s.slot_type
        FROM bookings b JOIN vehicles v ON v.id = b.vehicle_id
        JOIN slots s ON s.id = b.slot_id WHERE b.id = %s FOR UPDATE
    """, (booking_id,))
    return cursor.fetchone()


def update_booking_window(cursor, booking_id: int, start_at: datetime, end_at: datetime,
                          duration: float, hourly_rate: float, fee: float) -> None:
    cursor.execute("""
        UPDATE bookings SET start_time = %s, end_time = %s, duration_hours = %s,
            hourly_rate = %s, estimated_fee = %s, total_amount = %s WHERE id = %s
    """, (start_at, end_at, duration, hourly_rate, fee, fee, booking_id))

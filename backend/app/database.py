"""Direct MySQL connections, schema setup, and feature queries."""

from __future__ import annotations

import os
import re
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


SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS gates (
        id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(50) NOT NULL UNIQUE,
        is_active BOOLEAN NOT NULL DEFAULT TRUE
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS rates (
        id INT AUTO_INCREMENT PRIMARY KEY,
        vehicle_type VARCHAR(20) NOT NULL,
        slot_type VARCHAR(20) NOT NULL,
        hourly_rate DOUBLE NOT NULL,
        UNIQUE KEY uq_rates_vehicle_slot (vehicle_type, slot_type)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS slots (
        id INT AUTO_INCREMENT PRIMARY KEY,
        slot_code VARCHAR(20) NOT NULL UNIQUE,
        area VARCHAR(100) NOT NULL,
        floor VARCHAR(10) NOT NULL,
        road_no VARCHAR(30),
        building_name VARCHAR(100),
        slot_type VARCHAR(20) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'active',
        latitude DOUBLE,
        longitude DOUBLE,
        created_at DATETIME NOT NULL,
        INDEX ix_slots_area (area)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS system_settings (
        `key` VARCHAR(50) PRIMARY KEY,
        `value` VARCHAR(100) NOT NULL
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS vouchers (
        id INT AUTO_INCREMENT PRIMARY KEY,
        code VARCHAR(30) NOT NULL UNIQUE,
        discount_type VARCHAR(20) NOT NULL,
        discount_value DOUBLE NOT NULL,
        valid_from DATETIME NOT NULL,
        valid_to DATETIME NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        vehicle_type VARCHAR(20),
        INDEX ix_vouchers_code (code)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        email VARCHAR(150) NOT NULL UNIQUE,
        phone VARCHAR(20) NOT NULL,
        password_hash VARCHAR(255) NOT NULL,
        role VARCHAR(20) NOT NULL DEFAULT 'driver',
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        gate_id INT,
        created_at DATETIME NOT NULL,
        INDEX ix_users_email (email),
        FOREIGN KEY (gate_id) REFERENCES gates(id)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS vehicles (
        id INT AUTO_INCREMENT PRIMARY KEY,
        owner_id INT NOT NULL,
        plate_number VARCHAR(30) NOT NULL UNIQUE,
        vehicle_type VARCHAR(20) NOT NULL,
        created_at DATETIME NOT NULL,
        INDEX ix_vehicles_owner_id (owner_id),
        INDEX ix_vehicles_plate_number (plate_number),
        FOREIGN KEY (owner_id) REFERENCES users(id)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS bookings (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        vehicle_id INT NOT NULL,
        slot_id INT NOT NULL,
        start_time DATETIME NOT NULL,
        end_time DATETIME NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'pending',
        hourly_rate DOUBLE NOT NULL,
        duration_hours DOUBLE NOT NULL,
        estimated_fee DOUBLE NOT NULL,
        voucher_id INT,
        discount_amount DOUBLE NOT NULL DEFAULT 0,
        total_amount DOUBLE NOT NULL,
        refund_amount DOUBLE NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL,
        cancelled_at DATETIME,
        INDEX ix_bookings_end_time (end_time),
        INDEX ix_bookings_slot_id (slot_id),
        INDEX ix_bookings_start_time (start_time),
        INDEX ix_bookings_user_id (user_id),
        INDEX ix_bookings_vehicle_id (vehicle_id),
        FOREIGN KEY (slot_id) REFERENCES slots(id),
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (vehicle_id) REFERENCES vehicles(id),
        FOREIGN KEY (voucher_id) REFERENCES vouchers(id)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS parking_sessions (
        id INT AUTO_INCREMENT PRIMARY KEY,
        booking_id INT NOT NULL,
        vehicle_id INT NOT NULL,
        slot_id INT NOT NULL,
        entry_time DATETIME NOT NULL,
        exit_time DATETIME,
        entry_gate_id INT NOT NULL,
        exit_gate_id INT,
        status VARCHAR(20) NOT NULL DEFAULT 'active',
        entry_plate_image VARCHAR(255),
        exit_plate_image VARCHAR(255),
        is_overstay BOOLEAN NOT NULL DEFAULT FALSE,
        INDEX ix_sessions_booking (booking_id),
        INDEX ix_sessions_slot (slot_id),
        INDEX ix_sessions_vehicle (vehicle_id),
        FOREIGN KEY (booking_id) REFERENCES bookings(id),
        FOREIGN KEY (entry_gate_id) REFERENCES gates(id),
        FOREIGN KEY (exit_gate_id) REFERENCES gates(id),
        FOREIGN KEY (slot_id) REFERENCES slots(id),
        FOREIGN KEY (vehicle_id) REFERENCES vehicles(id)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS violations (
        id INT AUTO_INCREMENT PRIMARY KEY,
        session_id INT NOT NULL UNIQUE,
        vehicle_id INT NOT NULL,
        overstay_minutes INT NOT NULL,
        fine_amount DOUBLE NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'pending',
        waive_reason VARCHAR(255),
        waived_by INT,
        created_at DATETIME NOT NULL,
        INDEX ix_violations_vehicle_id (vehicle_id),
        FOREIGN KEY (session_id) REFERENCES parking_sessions(id),
        FOREIGN KEY (vehicle_id) REFERENCES vehicles(id),
        FOREIGN KEY (waived_by) REFERENCES users(id)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS payments (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        booking_id INT,
        violation_id INT,
        amount DOUBLE NOT NULL,
        method VARCHAR(20) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'pending',
        transaction_id VARCHAR(100) UNIQUE,
        paid_at DATETIME,
        created_at DATETIME NOT NULL,
        INDEX ix_payments_booking_id (booking_id),
        INDEX ix_payments_user_id (user_id),
        INDEX ix_payments_violation_id (violation_id),
        FOREIGN KEY (booking_id) REFERENCES bookings(id),
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (violation_id) REFERENCES violations(id)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS invoices (
        id INT AUTO_INCREMENT PRIMARY KEY,
        invoice_number VARCHAR(30) NOT NULL UNIQUE,
        payment_id INT NOT NULL UNIQUE,
        emailed_at DATETIME,
        created_at DATETIME NOT NULL,
        INDEX ix_invoices_invoice_number (invoice_number),
        FOREIGN KEY (payment_id) REFERENCES payments(id)
    ) ENGINE=InnoDB""",
)


def init_db() -> None:
    """Create the configured database and project tables if they are missing."""
    settings = _connection_settings()
    database_name = settings.pop("database")
    if not re.fullmatch(r"[A-Za-z0-9_]+", database_name):
        raise RuntimeError("DATABASE_URL must end with a valid MySQL database name.")
    server = mysql.connector.connect(**settings)
    server_cursor = server.cursor()
    try:
        server_cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{database_name}`")
    finally:
        server_cursor.close()
        server.close()

    db = get_db()
    cursor = db.cursor()
    try:
        for statement in SCHEMA_STATEMENTS:
            cursor.execute(statement)
        db.commit()
    finally:
        cursor.close()
        db.close()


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

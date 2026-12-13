"""Shared MySQL connection and initial table setup."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import mysql.connector
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def get_db():
    """Open a MySQL connection using settings from backend/.env."""
    kwargs = dict(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "parkinglagbe"),
    )
    if os.getenv("DB_SSL", "").lower() in ("1", "true", "yes"):
        import certifi
        kwargs.update(
            ssl_ca=os.getenv("DB_SSL_CA") or certifi.where(),
            ssl_verify_cert=True,
            ssl_verify_identity=True,
        )
    return mysql.connector.connect(**kwargs)


def utcnow() -> datetime:
    """Return a naive UTC datetime for MySQL DATETIME columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def init_db() -> None:
    """Create shared project tables if they do not exist yet."""
    statements = (
        """CREATE TABLE IF NOT EXISTS parking_areas (
            id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(120) NOT NULL UNIQUE,
            address VARCHAR(255), latitude DOUBLE, longitude DOUBLE,
            is_active BOOLEAN NOT NULL DEFAULT TRUE, created_at DATETIME NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS slots (
            id INT AUTO_INCREMENT PRIMARY KEY, code VARCHAR(40) NOT NULL UNIQUE,
            area_id INT NOT NULL, floor VARCHAR(10) NOT NULL, slot_type VARCHAR(20) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'active', created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            INDEX ix_slots_area_floor_type (area_id, floor, slot_type),
            FOREIGN KEY (area_id) REFERENCES parking_areas(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS bookings (
            id INT AUTO_INCREMENT PRIMARY KEY, slot_id INT NOT NULL,
            vehicle_plate VARCHAR(30) NOT NULL, start_at DATETIME NOT NULL, end_at DATETIME NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'pending', created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL, INDEX ix_bookings_slot_window (slot_id, start_at, end_at, status),
            FOREIGN KEY (slot_id) REFERENCES slots(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS parking_sessions (
            id INT AUTO_INCREMENT PRIMARY KEY, booking_id INT NULL, slot_id INT NOT NULL,
            vehicle_plate VARCHAR(30) NOT NULL, gate VARCHAR(60), entry_at DATETIME NOT NULL,
            exit_at DATETIME NULL, status VARCHAR(20) NOT NULL DEFAULT 'active',
            INDEX ix_sessions_open (slot_id, exit_at),
            FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE SET NULL,
            FOREIGN KEY (slot_id) REFERENCES slots(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS users (
            id INT AUTO_INCREMENT PRIMARY KEY, full_name VARCHAR(120) NOT NULL,
            email VARCHAR(254) NOT NULL UNIQUE, phone VARCHAR(30) NOT NULL,
            nid_no VARCHAR(17) NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            account_role VARCHAR(20) NOT NULL DEFAULT 'driver',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at DATETIME NOT NULL,
            INDEX ix_users_role_active (account_role, is_active))""",
        """CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash CHAR(64) PRIMARY KEY, user_id INT NOT NULL,
            expires_at DATETIME NOT NULL, created_at DATETIME NOT NULL,
            INDEX ix_auth_sessions_user (user_id), INDEX ix_auth_sessions_expiry (expires_at),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS booking_owners (
            booking_id INT PRIMARY KEY, user_id INT NOT NULL,
            FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            INDEX ix_booking_owners_user (user_id))""",
        """CREATE TABLE IF NOT EXISTS booking_presets (
            id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL,
            name VARCHAR(80) NOT NULL, vehicle_id INT NOT NULL, area_id INT NOT NULL,
            start_time TIME NOT NULL, end_time TIME NOT NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
            UNIQUE KEY ux_booking_presets_user_name (user_id, name),
            INDEX ix_booking_presets_user (user_id),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (area_id) REFERENCES parking_areas(id) ON DELETE CASCADE)""",
    )
    db = get_db()
    try:
        cursor = db.cursor()
        try:
            for statement in statements:
                cursor.execute(statement)
            # Older databases were created before the NID column existed.
            cursor.execute("""SELECT COUNT(*) FROM information_schema.columns
                              WHERE table_schema=DATABASE() AND table_name='users'
                                AND column_name='nid_no'""")
            if not cursor.fetchone()[0]:
                # Two separate steps: TiDB cannot add a column and a UNIQUE key in one ALTER.
                cursor.execute("ALTER TABLE users ADD COLUMN nid_no VARCHAR(17) NULL AFTER phone")
            cursor.execute("""SELECT COUNT(*) FROM information_schema.statistics
                              WHERE table_schema=DATABASE() AND table_name='users'
                                AND column_name='nid_no' AND non_unique=0""")
            if not cursor.fetchone()[0]:
                cursor.execute("ALTER TABLE users ADD UNIQUE INDEX ux_users_nid_no (nid_no)")
        finally:
            cursor.close()
        db.commit()
    finally:
        db.close()


def create_user(db, *, full_name: str, email: str, phone: str,
                password_hash: str, role: str = "driver",
                nid_no: str | None = None) -> int:
    cursor = db.cursor()
    try:
        cursor.execute(
            """INSERT INTO users (full_name,email,phone,nid_no,password_hash,account_role,created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (full_name, email, phone, nid_no, password_hash, role, utcnow()),
        )
        return int(cursor.lastrowid)
    finally:
        cursor.close()


def get_user_by_nid(db, nid_no: str) -> dict | None:
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id FROM users WHERE nid_no=%s", (nid_no,))
        return cursor.fetchone()
    finally:
        cursor.close()


def get_user_by_email(db, email: str) -> dict | None:
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT id,full_name,email,phone,password_hash,account_role AS role,is_active
                          FROM users WHERE email=%s""", (email,))
        return cursor.fetchone()
    finally:
        cursor.close()


def get_user_by_id(db, user_id: int) -> dict | None:
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id,full_name,email,phone,account_role AS role,is_active FROM users WHERE id=%s", (user_id,))
        return cursor.fetchone()
    finally:
        cursor.close()


def store_auth_session(db, token_hash: str, user_id: int, expires_at: datetime) -> None:
    cursor = db.cursor()
    try:
        cursor.execute("INSERT INTO auth_sessions (token_hash,user_id,expires_at,created_at) VALUES (%s,%s,%s,%s)",
                       (token_hash, user_id, expires_at, utcnow()))
    finally:
        cursor.close()


def get_session_user(db, token_hash: str) -> dict | None:
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT u.id,u.full_name,u.email,u.phone,u.account_role AS role,u.is_active
                          FROM auth_sessions s JOIN users u ON u.id=s.user_id
                          WHERE s.token_hash=%s AND s.expires_at>%s""", (token_hash, utcnow()))
        return cursor.fetchone()
    finally:
        cursor.close()


def revoke_auth_session(db, token_hash: str) -> None:
    cursor = db.cursor()
    try:
        cursor.execute("DELETE FROM auth_sessions WHERE token_hash=%s", (token_hash,))
    finally:
        cursor.close()


def list_user_bookings(db, user_id: int) -> list[dict]:
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT b.id,b.slot_id,s.code AS slot_code,a.name AS area_name,
                          b.vehicle_plate,b.start_at,b.end_at,b.status,b.created_at,
                          EXISTS (SELECT 1 FROM parking_sessions p
                                  WHERE p.booking_id=b.id AND p.exit_at IS NULL) AS checked_in
                          FROM booking_owners o JOIN bookings b ON b.id=o.booking_id
                          JOIN slots s ON s.id=b.slot_id JOIN parking_areas a ON a.id=s.area_id
                          WHERE o.user_id=%s ORDER BY b.start_at DESC""", (user_id,))
        return list(cursor.fetchall())
    finally:
        cursor.close()


def list_booking_presets(db, user_id: int) -> list[dict]:
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT p.id, p.name, p.vehicle_id, p.area_id,
                          TIME_FORMAT(p.start_time, '%H:%i') AS start_time,
                          TIME_FORMAT(p.end_time, '%H:%i') AS end_time,
                          v.plate AS vehicle_plate, a.name AS area_name
                          FROM booking_presets p
                          LEFT JOIN vehicles v ON v.id = p.vehicle_id AND v.user_id = p.user_id
                          JOIN parking_areas a ON a.id = p.area_id
                          WHERE p.user_id = %s ORDER BY p.name, p.id""", (user_id,))
        return list(cursor.fetchall())
    finally:
        cursor.close()


def get_booking_preset(db, preset_id: int, user_id: int) -> dict | None:
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT id, name, vehicle_id, area_id,
                          TIME_FORMAT(start_time, '%H:%i') AS start_time,
                          TIME_FORMAT(end_time, '%H:%i') AS end_time
                          FROM booking_presets WHERE id = %s AND user_id = %s""",
                       (preset_id, user_id))
        return cursor.fetchone()
    finally:
        cursor.close()


def save_booking_preset(db, user_id: int, name: str, vehicle_id: int, area_id: int,
                        start_time, end_time, now: datetime, preset_id: int | None = None) -> int:
    cursor = db.cursor()
    try:
        if preset_id is None:
            cursor.execute("""INSERT INTO booking_presets
                              (user_id, name, vehicle_id, area_id, start_time, end_time, created_at, updated_at)
                              VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                           (user_id, name, vehicle_id, area_id, start_time, end_time, now, now))
            return int(cursor.lastrowid)
        cursor.execute("""UPDATE booking_presets SET name = %s, vehicle_id = %s, area_id = %s,
                          start_time = %s, end_time = %s, updated_at = %s
                          WHERE id = %s AND user_id = %s""",
                       (name, vehicle_id, area_id, start_time, end_time, now, preset_id, user_id))
        return preset_id if cursor.rowcount else 0
    finally:
        cursor.close()


def delete_booking_preset(db, preset_id: int, user_id: int) -> bool:
    cursor = db.cursor()
    try:
        cursor.execute("DELETE FROM booking_presets WHERE id = %s AND user_id = %s",
                       (preset_id, user_id))
        return cursor.rowcount > 0
    finally:
        cursor.close()


def list_slot_bookings_in_window(db, slot_id: int, start_at: datetime,
                                 end_at: datetime, exclude_booking_id: int | None = None) -> list[dict]:
    """Return active bookings that overlap a slot timeline window."""
    cursor = db.cursor(dictionary=True)
    try:
        sql = """SELECT id, start_at, end_at FROM bookings
                 WHERE slot_id=%s AND status IN ('pending','confirmed')
                   AND start_at < %s AND end_at > %s"""
        params: list[object] = [slot_id, end_at, start_at]
        if exclude_booking_id is not None:
            sql += " AND id <> %s"
            params.append(exclude_booking_id)
        sql += " ORDER BY start_at"
        cursor.execute(sql, tuple(params))
        return list(cursor.fetchall())
    finally:
        cursor.close()


def assign_booking_owner(db, booking_id: int, user_id: int) -> None:
    cursor = db.cursor()
    try:
        cursor.execute("INSERT INTO booking_owners (booking_id,user_id) VALUES (%s,%s)", (booking_id, user_id))
    finally:
        cursor.close()


def user_owns_booking(db, booking_id: int, user_id: int) -> bool:
    cursor = db.cursor()
    try:
        cursor.execute("SELECT 1 FROM booking_owners WHERE booking_id=%s AND user_id=%s", (booking_id, user_id))
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def cancel_user_booking(db, booking_id: int, user_id: int, now: datetime) -> str:
    """Cancel an upcoming pending/confirmed booking owned by this driver."""
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT b.status, b.start_at
                          FROM bookings b JOIN booking_owners o ON o.booking_id=b.id
                          WHERE b.id=%s AND o.user_id=%s FOR UPDATE""",
                       (booking_id, user_id))
        booking = cursor.fetchone()
        if booking is None:
            return "not_found"
        if booking["status"] not in ("pending", "confirmed"):
            return "not_cancellable"
        if booking["start_at"] <= now:
            return "already_started"
        cursor.execute("UPDATE bookings SET status='cancelled', updated_at=%s WHERE id=%s",
                       (now, booking_id))
        return "cancelled"
    finally:
        cursor.close()

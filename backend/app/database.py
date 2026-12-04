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
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "parkinglagbe"),
    )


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
    )
    db = get_db()
    try:
        cursor = db.cursor()
        try:
            for statement in statements:
                cursor.execute(statement)
        finally:
            cursor.close()
        db.commit()
    finally:
        db.close()

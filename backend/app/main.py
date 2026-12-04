"""ParkingLagbe availability API using direct MySQL Connector queries."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

import mysql.connector
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

load_dotenv()


def get_db():
    """Open a direct MySQL connection using the project's environment settings."""
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "parkinglagbe"),
    )


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def init_db() -> None:
    """Create the dashboard tables using plain MySQL DDL."""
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


class SlotType(str, Enum):
    CAR = "Car"
    BIKE = "Bike"
    ELECTRIC = "Electric"
    HANDICAP = "Handicap"

    @property
    def short_code(self) -> str:
        return {self.CAR: "CAR", self.BIKE: "BIKE", self.ELECTRIC: "EV", self.HANDICAP: "HC"}[self]


class SlotStatus(str, Enum):
    ACTIVE = "active"
    MAINTENANCE = "maintenance"


class AvailabilityState(str, Enum):
    VACANT = "vacant"
    OCCUPIED = "occupied"
    MAINTENANCE = "maintenance"


class FilterOptions(BaseModel):
    floors: list[str]
    types: list[SlotType]


class SlotAvailability(BaseModel):
    id: int
    code: str
    area_id: int
    floor: str
    type: SlotType
    type_code: str
    state: AvailabilityState


class AreaAvailability(BaseModel):
    id: int
    name: str
    address: str | None
    latitude: float | None = None
    longitude: float | None = None
    bookable: int
    vacant: int
    occupied: int
    maintenance: int
    occupancy_percent: int


class DashboardSummary(BaseModel):
    bookable: int
    vacant: int
    occupied: int
    maintenance: int
    area_count: int


class DashboardResponse(BaseModel):
    summary: DashboardSummary
    areas: list[AreaAvailability]
    slots: list[SlotAvailability]
    options: FilterOptions


class BookingRequest(BaseModel):
    slot_id: int = Field(gt=0)
    vehicle_plate: str = Field(min_length=2, max_length=30)
    start_at: datetime
    end_at: datetime


class BookingTimeUpdate(BaseModel):
    start_at: datetime
    end_at: datetime


class BookingResponse(BaseModel):
    id: int
    slot_id: int
    slot_code: str
    vehicle_plate: str
    start_at: datetime
    end_at: datetime
    status: str


@dataclass(frozen=True)
class AvailabilityFilters:
    floor: str | None = None
    slot_type: SlotType | None = None
    area_id: int | None = None


def _floor_sort_key(floor: str) -> tuple[int, int | str]:
    value = floor.strip().upper()
    if value == "G":
        return (0, 0)
    if value.isdigit():
        return (1, int(value))
    return (2, value)


def _cursor_rows(cursor, sql: str, params: tuple = ()) -> list[dict]:
    cursor.execute(sql, params)
    return list(cursor.fetchall())


def build_dashboard(db, filters: AvailabilityFilters | None = None,
                    now: datetime | None = None) -> DashboardResponse:
    """Build a filtered snapshot with parameterized, direct SQL queries."""
    filters = filters or AvailabilityFilters()
    now = now or utcnow()
    where = ["a.is_active = 1"]
    params: list[object] = []
    if filters.floor:
        where.append("LOWER(s.floor) = LOWER(%s)")
        params.append(filters.floor)
    if filters.slot_type:
        where.append("s.slot_type = %s")
        params.append(filters.slot_type.value)
    if filters.area_id:
        where.append("s.area_id = %s")
        params.append(filters.area_id)

    cursor = db.cursor(dictionary=True)
    try:
        rows = _cursor_rows(cursor, f"""
            SELECT s.id, s.code, s.area_id, s.floor, s.slot_type, s.status AS slot_status,
                   a.name AS area_name, a.address, a.latitude, a.longitude
            FROM slots s JOIN parking_areas a ON a.id = s.area_id
            WHERE {' AND '.join(where)}
            ORDER BY a.name, s.floor, s.code
        """, tuple(params))
        occupied_rows = _cursor_rows(cursor, """
            SELECT slot_id FROM parking_sessions
            WHERE exit_at IS NULL OR status = 'active'
            UNION
            SELECT slot_id FROM bookings
            WHERE status IN ('pending', 'confirmed') AND start_at <= %s AND end_at > %s
        """, (now, now))
        occupied_ids = {int(row["slot_id"]) for row in occupied_rows}
        option_rows = _cursor_rows(cursor, """
            SELECT DISTINCT s.floor, s.slot_type FROM slots s
            JOIN parking_areas a ON a.id = s.area_id WHERE a.is_active = 1
        """)
    finally:
        cursor.close()

    area_info: dict[int, dict] = {}
    counts: dict[int, dict[str, int]] = {}
    slot_items: list[SlotAvailability] = []
    for row in rows:
        area_id = int(row["area_id"])
        area_info[area_id] = row
        count = counts.setdefault(area_id, {"bookable": 0, "vacant": 0, "occupied": 0, "maintenance": 0})
        if row["slot_status"] == SlotStatus.MAINTENANCE.value:
            state = AvailabilityState.MAINTENANCE
            count["maintenance"] += 1
        elif int(row["id"]) in occupied_ids:
            state = AvailabilityState.OCCUPIED
            count["bookable"] += 1
            count["occupied"] += 1
        else:
            state = AvailabilityState.VACANT
            count["bookable"] += 1
            count["vacant"] += 1
        kind = SlotType(row["slot_type"])
        slot_items.append(SlotAvailability(id=int(row["id"]), code=row["code"], area_id=area_id,
            floor=row["floor"], type=kind, type_code=kind.short_code, state=state))

    areas = []
    for area_id, count in sorted(counts.items()):
        row = area_info[area_id]
        areas.append(AreaAvailability(id=area_id, name=row["area_name"], address=row["address"],
            latitude=row["latitude"], longitude=row["longitude"], **count,
            occupancy_percent=round(count["occupied"] / count["bookable"] * 100) if count["bookable"] else 0))

    summary = DashboardSummary(bookable=sum(x.bookable for x in areas), vacant=sum(x.vacant for x in areas),
        occupied=sum(x.occupied for x in areas), maintenance=sum(x.maintenance for x in areas), area_count=len(areas))
    return DashboardResponse(summary=summary, areas=areas,
        slots=slot_items, options=FilterOptions(
            floors=sorted({row["floor"] for row in option_rows}, key=_floor_sort_key),
            types=sorted({SlotType(row["slot_type"]) for row in option_rows}, key=lambda item: item.value)))


def normalize_datetime(value: datetime) -> datetime:
    """Store all request timestamps as naive UTC MySQL DATETIME values."""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def validate_booking_window(start_at: datetime, end_at: datetime) -> None:
    now = utcnow()
    if start_at <= now:
        raise HTTPException(status_code=422, detail="Booking start time must be in the future.")
    if end_at <= start_at:
        raise HTTPException(status_code=422, detail="Booking end time must be after its start time.")


def lock_bookable_slot(cursor, slot_id: int) -> dict | None:
    """Serialize booking writes for a slot and reject inactive/maintenance slots."""
    cursor.execute("""
        SELECT s.id, s.code, s.area_id, s.slot_type
        FROM slots s
        JOIN parking_areas a ON a.id = s.area_id
        WHERE s.id = %s AND s.status = 'active' AND a.is_active = 1
        FOR UPDATE
    """, (slot_id,))
    return cursor.fetchone()


def find_booking_conflict(cursor, slot_id: int, start_at: datetime, end_at: datetime,
                          exclude_booking_id: int | None = None) -> bool:
    """Use half-open intervals, so bookings that meet end-to-start do not overlap."""
    sql = """
        SELECT id FROM bookings
        WHERE slot_id = %s
          AND status IN ('pending', 'confirmed')
          AND start_at < %s
          AND end_at > %s
    """
    params: list[object] = [slot_id, end_at, start_at]
    if exclude_booking_id is not None:
        sql += " AND id <> %s"
        params.append(exclude_booking_id)
    sql += " LIMIT 1"
    cursor.execute(sql, tuple(params))
    return cursor.fetchone() is not None


def find_alternative_slots(cursor, slot: dict, start_at: datetime,
                           end_at: datetime) -> list[dict]:
    """Find free active slots of the same type, preferring the requested area."""
    cursor.execute("""
        SELECT s.id, s.code, s.floor, a.name AS area_name
        FROM slots s
        JOIN parking_areas a ON a.id = s.area_id
        WHERE s.slot_type = %s
          AND s.id <> %s
          AND s.status = 'active'
          AND a.is_active = 1
          AND NOT EXISTS (
              SELECT 1 FROM bookings b
              WHERE b.slot_id = s.id
                AND b.status IN ('pending', 'confirmed')
                AND b.start_at < %s AND b.end_at > %s
          )
          AND NOT EXISTS (
              SELECT 1 FROM parking_sessions p
              WHERE p.slot_id = s.id
                AND p.entry_at < %s
                AND (p.exit_at IS NULL OR p.exit_at > %s)
          )
        ORDER BY (s.area_id = %s) DESC, a.name, s.floor, s.code
    """, (slot["slot_type"], slot["id"], end_at, start_at, end_at, start_at, slot["area_id"]))
    return list(cursor.fetchall())


def booking_conflict_error(cursor, slot: dict, start_at: datetime,
                           end_at: datetime) -> HTTPException:
    alternatives = find_alternative_slots(cursor, slot, start_at, end_at)
    return HTTPException(status_code=409, detail={
        "message": "This slot is already booked for part or all of that time window.",
        "alternatives": alternatives,
    })


app = FastAPI(title="ParkingLagbe? API", version="0.1.0",
              description="Availability dashboard and booking conflict checks.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/availability/dashboard", response_model=DashboardResponse, tags=["availability"])
def dashboard(floor: str | None = None,
              slot_type: SlotType | None = Query(None, alias="type"), area_id: int | None = Query(None, ge=1)):
    db = get_db()
    try:
        return build_dashboard(db, AvailabilityFilters(floor, slot_type, area_id))
    finally:
        db.close()


@app.post("/api/v1/bookings", response_model=BookingResponse, status_code=201,
          tags=["bookings"])
def create_booking(request: BookingRequest) -> BookingResponse:
    start_at = normalize_datetime(request.start_at)
    end_at = normalize_datetime(request.end_at)
    plate = request.vehicle_plate.strip().upper()
    if len(plate) < 2:
        raise HTTPException(status_code=422, detail="Vehicle plate is required.")
    validate_booking_window(start_at, end_at)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        slot = lock_bookable_slot(cursor, request.slot_id)
        if slot is None:
            raise HTTPException(status_code=404, detail="Active parking slot not found.")
        if find_booking_conflict(cursor, slot["id"], start_at, end_at):
            raise booking_conflict_error(cursor, slot, start_at, end_at)

        now = utcnow()
        cursor.execute("""
            INSERT INTO bookings
                (slot_id, vehicle_plate, start_at, end_at, status, created_at, updated_at)
            VALUES (%s, %s, %s, %s, 'pending', %s, %s)
        """, (slot["id"], plate, start_at, end_at, now, now))
        booking_id = cursor.lastrowid
        db.commit()
        return BookingResponse(id=booking_id, slot_id=slot["id"], slot_code=slot["code"],
            vehicle_plate=plate, start_at=start_at, end_at=end_at, status="pending")
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@app.put("/api/v1/bookings/{booking_id}", response_model=BookingResponse,
         tags=["bookings"])
def update_booking(booking_id: int, request: BookingTimeUpdate) -> BookingResponse:
    start_at = normalize_datetime(request.start_at)
    end_at = normalize_datetime(request.end_at)
    validate_booking_window(start_at, end_at)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT id, slot_id, vehicle_plate, start_at, end_at, status
            FROM bookings WHERE id = %s FOR UPDATE
        """, (booking_id,))
        booking = cursor.fetchone()
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if booking["status"] not in ("pending", "confirmed"):
            raise HTTPException(status_code=409, detail="Only pending or confirmed bookings can be changed.")
        if booking["start_at"] <= utcnow():
            raise HTTPException(status_code=409, detail="A booking cannot be changed after it has started.")

        slot = lock_bookable_slot(cursor, booking["slot_id"])
        if slot is None:
            raise HTTPException(status_code=409, detail="This booking's slot is inactive or in maintenance.")
        if find_booking_conflict(cursor, slot["id"], start_at, end_at, exclude_booking_id=booking_id):
            raise booking_conflict_error(cursor, slot, start_at, end_at)

        cursor.execute("""
            UPDATE bookings SET start_at = %s, end_at = %s, updated_at = %s
            WHERE id = %s
        """, (start_at, end_at, utcnow(), booking_id))
        db.commit()
        return BookingResponse(id=booking_id, slot_id=slot["id"], slot_code=slot["code"],
            vehicle_plate=booking["vehicle_plate"], start_at=start_at, end_at=end_at,
            status=booking["status"])
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


if __name__ == "__main__":
    init_db()
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)

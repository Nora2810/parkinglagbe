"""ParkingLagbe? API — Module 1 F3: real-time availability dashboard.

Everything for this module lives in this one file:

    py -3 -m app.main             start the API (http://127.0.0.1:8000)
    py -3 -m app.main --seed      add demo data matching the Figma design
    py -3 -m app.main --seed --force   wipe and re-seed

The frontend is in ../frontend and talks to /api/v1/availability/*.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Annotated

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    create_engine,
    func,
    or_,
    select,
    union,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./parkinglagbe.db")
_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db


def get_session_factory():
    """For the WebSocket, which has no request-scoped dependency."""
    return SessionLocal


def init_db() -> None:
    """Create tables locally; production uses Alembic."""
    Base.metadata.create_all(bind=engine)


def utcnow() -> datetime:
    """Naive UTC, consistent for MySQL DATETIME and SQLite."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


class SlotType(str, Enum):
    CAR = "Car"
    BIKE = "Bike"
    ELECTRIC = "Electric"
    HANDICAP = "Handicap"

    @property
    def short_code(self) -> str:
        return {SlotType.CAR: "CAR", SlotType.BIKE: "BIKE",
                SlotType.ELECTRIC: "EV", SlotType.HANDICAP: "HC"}[self]


class SlotStatus(str, Enum):
    ACTIVE = "active"
    MAINTENANCE = "maintenance"


class BookingStatus(str, Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class AvailabilityState(str, Enum):
    VACANT = "vacant"
    OCCUPIED = "occupied"
    MAINTENANCE = "maintenance"


class ParkingArea(Base):
    __tablename__ = "parking_areas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)   # Module 4 map
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)  # Module 4 map
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    slots: Mapped[list["Slot"]] = relationship(back_populates="area")


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (Index("ix_slots_area_floor_type", "area_id", "floor", "slot_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    area_id: Mapped[int] = mapped_column(
        ForeignKey("parking_areas.id", ondelete="CASCADE"), nullable=False
    )
    floor: Mapped[str] = mapped_column(String(10), nullable=False)
    slot_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=SlotStatus.ACTIVE.value, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    area: Mapped["ParkingArea"] = relationship(back_populates="slots")
    bookings: Mapped[list["Booking"]] = relationship(back_populates="slot")
    sessions: Mapped[list["ParkingSession"]] = relationship(back_populates="slot")


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (Index("ix_bookings_slot_window", "slot_id", "start_at", "end_at", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slot_id: Mapped[int] = mapped_column(
        ForeignKey("slots.id", ondelete="CASCADE"), nullable=False
    )
    vehicle_plate: Mapped[str] = mapped_column(String(30), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=BookingStatus.PENDING.value, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    slot: Mapped["Slot"] = relationship(back_populates="bookings")


class ParkingSession(Base):
    __tablename__ = "parking_sessions"
    __table_args__ = (Index("ix_sessions_open", "slot_id", "exit_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    booking_id: Mapped[int | None] = mapped_column(
        ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True
    )
    slot_id: Mapped[int] = mapped_column(
        ForeignKey("slots.id", ondelete="CASCADE"), nullable=False
    )
    vehicle_plate: Mapped[str] = mapped_column(String(30), nullable=False)
    gate: Mapped[str | None] = mapped_column(String(60), nullable=True)
    entry_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    exit_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)

    slot: Mapped["Slot"] = relationship(back_populates="sessions")


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class AppliedFilters(BaseModel):
    floor: str | None = None
    slot_type: SlotType | None = None
    area_id: int | None = None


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


class FloorGroup(BaseModel):
    floor: str
    label: str
    vacant: int
    occupied: int
    slots: list[SlotAvailability]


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
    generated_at: datetime
    version: int
    last_changed_at: datetime
    filters: AppliedFilters
    summary: DashboardSummary
    areas: list[AreaAvailability]
    slots: list[SlotAvailability]
    floor_groups: list[FloorGroup]
    options: FilterOptions


class NotifyRequest(BaseModel):
    reason: str = Field(default="external-change", max_length=120)


class NotifyResponse(BaseModel):
    accepted: bool
    version: int


# ---------------------------------------------------------------------------
# Availability logic + live-update bus
# ---------------------------------------------------------------------------

REFRESH_SECONDS = 5


@dataclass(frozen=True)
class AvailabilityFilters:
    floor: str | None = None
    slot_type: SlotType | None = None
    area_id: int | None = None


class AvailabilityEventBus:
    """Pub/sub for changes made by entry/exit/booking modules."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict]] = set()
        self._version = 0
        self._last_changed_at = utcnow()
        self._lock = threading.RLock()

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    @property
    def last_changed_at(self) -> datetime:
        with self._lock:
            return self._last_changed_at

    async def publish(self, reason: str = "update") -> dict:
        with self._lock:
            self._version += 1
            self._last_changed_at = utcnow()
            event = {
                "type": "availability_changed",
                "reason": reason,
                "version": self._version,
                "changed_at": self._last_changed_at.isoformat(),
            }
            for queue in tuple(self._subscribers):
                queue.put_nowait(event)
        return event

    async def subscribe(self) -> asyncio.Queue[dict]:
        queue: asyncio.Queue[dict] = asyncio.Queue()
        with self._lock:
            self._subscribers.add(queue)
        return queue

    async def unsubscribe(self, queue: asyncio.Queue[dict]) -> None:
        with self._lock:
            self._subscribers.discard(queue)


availability_events = AvailabilityEventBus()


def _floor_sort_key(floor: str) -> tuple[int, int | str]:
    value = floor.strip().upper()
    if value == "G":
        return (0, 0)
    if value.isdigit():
        return (1, int(value))
    return (2, value)


def _floor_label(floor: str) -> str:
    return "Ground floor" if floor.strip().upper() == "G" else f"Floor {floor}"


def _slot_query(filters: AvailabilityFilters):
    stmt = select(Slot, ParkingArea).join(ParkingArea, Slot.area_id == ParkingArea.id)
    if filters.floor:
        stmt = stmt.where(func.lower(Slot.floor) == filters.floor.lower())
    if filters.slot_type:
        stmt = stmt.where(Slot.slot_type == filters.slot_type.value)
    if filters.area_id:
        stmt = stmt.where(Slot.area_id == filters.area_id)
    return stmt.order_by(ParkingArea.name, Slot.floor, Slot.code)


def _occupied_slot_ids(db: Session, now: datetime) -> set[int]:
    """Open sessions + pending/confirmed bookings covering `now`."""
    open_sessions = select(ParkingSession.slot_id).where(
        or_(ParkingSession.exit_at.is_(None), ParkingSession.status == "active")
    )
    live_bookings = select(Booking.slot_id).where(
        Booking.status.in_((BookingStatus.PENDING.value, BookingStatus.CONFIRMED.value)),
        Booking.start_at <= now,
        Booking.end_at > now,
    )
    return set(db.execute(union(open_sessions, live_bookings)).scalars().all())


def _options(db: Session) -> FilterOptions:
    rows = db.execute(
        select(Slot.floor, Slot.slot_type)
        .join(ParkingArea, Slot.area_id == ParkingArea.id)
        .where(ParkingArea.is_active.is_(True))
    ).all()
    return FilterOptions(
        floors=sorted({row[0] for row in rows}, key=_floor_sort_key),
        types=sorted({SlotType(row[1]) for row in rows}, key=lambda item: item.value),
    )


def build_dashboard(
    db: Session,
    filters: AvailabilityFilters | None = None,
    now: datetime | None = None,
) -> DashboardResponse:
    """One filtered snapshot: summary, area cards, slot map and options."""
    filters = filters or AvailabilityFilters()
    now = now or utcnow()
    rows = db.execute(_slot_query(filters)).all()
    occupied_ids = _occupied_slot_ids(db, now)

    area_meta: dict[int, ParkingArea] = {}
    area_counts: dict[int, dict[str, int]] = {}
    floor_counts: dict[str, dict[str, int]] = {}
    slots: list[SlotAvailability] = []

    for slot, area in rows:
        if not area.is_active:
            continue
        area_meta[slot.area_id] = area
        counts = area_counts.setdefault(slot.area_id, _empty_counts())
        floor_counts.setdefault(slot.floor, _empty_counts())

        if slot.status == SlotStatus.MAINTENANCE.value:
            state = AvailabilityState.MAINTENANCE
            counts["maintenance"] += 1
        elif slot.id in occupied_ids:
            state = AvailabilityState.OCCUPIED
            counts["bookable"] += 1
            counts["occupied"] += 1
            floor_counts[slot.floor]["occupied"] += 1
        else:
            state = AvailabilityState.VACANT
            counts["bookable"] += 1
            counts["vacant"] += 1
            floor_counts[slot.floor]["vacant"] += 1

        slot_type = SlotType(slot.slot_type)
        slots.append(SlotAvailability(
            id=slot.id, code=slot.code, area_id=slot.area_id, floor=slot.floor,
            type=slot_type, type_code=slot_type.short_code, state=state,
        ))

    areas = [
        _area_dto(area_meta[area_id], counts)
        for area_id, counts in sorted(area_counts.items())
    ]
    floor_groups = [
        FloorGroup(
            floor=floor,
            label=_floor_label(floor),
            vacant=counts["vacant"],
            occupied=counts["occupied"],
            slots=[slot for slot in slots if slot.floor == floor],
        )
        for floor, counts in sorted(floor_counts.items(), key=lambda item: _floor_sort_key(item[0]))
    ]
    summary = DashboardSummary(
        bookable=sum(c["bookable"] for c in area_counts.values()),
        vacant=sum(c["vacant"] for c in area_counts.values()),
        occupied=sum(c["occupied"] for c in area_counts.values()),
        maintenance=sum(c["maintenance"] for c in area_counts.values()),
        area_count=len(areas),
    )
    return DashboardResponse(
        generated_at=now,
        version=availability_events.version,
        last_changed_at=availability_events.last_changed_at,
        filters=AppliedFilters(floor=filters.floor, slot_type=filters.slot_type,
                               area_id=filters.area_id),
        summary=summary,
        areas=areas,
        slots=slots,
        floor_groups=floor_groups,
        options=_options(db),
    )


def _empty_counts() -> dict[str, int]:
    return {"bookable": 0, "vacant": 0, "occupied": 0, "maintenance": 0}


def _area_dto(area: ParkingArea, counts: dict[str, int]) -> AreaAvailability:
    bookable = counts["bookable"]
    return AreaAvailability(
        id=area.id, name=area.name, address=area.address,
        latitude=area.latitude, longitude=area.longitude,
        bookable=bookable, vacant=counts["vacant"], occupied=counts["occupied"],
        maintenance=counts["maintenance"],
        occupancy_percent=round(counts["occupied"] / bookable * 100) if bookable else 0,
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

app = FastAPI(
    title="ParkingLagbe? API",
    version="0.1.0",
    description="Module 1 F3 availability dashboard.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _filters(
    floor: str | None,
    slot_type: SlotType | None,
    area_id: int | None,
) -> AvailabilityFilters:
    return AvailabilityFilters(floor=floor, slot_type=slot_type, area_id=area_id)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/availability/dashboard", response_model=DashboardResponse,
         tags=["availability"])
def dashboard(
    db: Annotated[Session, Depends(get_db)],
    floor: Annotated[str | None, Query(description="e.g. G, 1, 2")] = None,
    slot_type: Annotated[SlotType | None, Query(alias="type")] = None,
    area_id: Annotated[int | None, Query(ge=1)] = None,
) -> DashboardResponse:
    return build_dashboard(db, _filters(floor, slot_type, area_id))


@app.get("/api/v1/availability/slots", response_model=list[SlotAvailability],
         tags=["availability"])
def slots(
    db: Annotated[Session, Depends(get_db)],
    floor: Annotated[str | None, Query(description="e.g. G, 1, 2")] = None,
    slot_type: Annotated[SlotType | None, Query(alias="type")] = None,
    area_id: Annotated[int | None, Query(ge=1)] = None,
) -> list[SlotAvailability]:
    return build_dashboard(db, _filters(floor, slot_type, area_id)).slots


@app.get("/api/v1/availability/areas", response_model=list[AreaAvailability],
         tags=["availability"])
def areas(
    db: Annotated[Session, Depends(get_db)],
    floor: Annotated[str | None, Query(description="e.g. G, 1, 2")] = None,
    slot_type: Annotated[SlotType | None, Query(alias="type")] = None,
) -> list[AreaAvailability]:
    return build_dashboard(db, _filters(floor, slot_type, None)).areas


@app.post("/api/v1/availability/notify", response_model=NotifyResponse,
          tags=["availability"])
async def notify(payload: NotifyRequest) -> NotifyResponse:
    """Call after a booking/entry/exit change: `POST .../notify`."""
    event = await availability_events.publish(payload.reason)
    return NotifyResponse(accepted=True, version=event["version"])


@app.websocket("/api/v1/availability/ws")
async def availability_ws(
    websocket: WebSocket,
    factory=Depends(get_session_factory),
) -> None:
    """Snapshot on connect, on change events, and every REFRESH_SECONDS."""
    await websocket.accept()
    floor = websocket.query_params.get("floor") or None
    area_raw = websocket.query_params.get("area_id")
    try:
        area_id = int(area_raw) if area_raw else None
    except ValueError:
        await websocket.close(code=1008, reason="Invalid area_id")
        return

    type_raw = websocket.query_params.get("type")
    slot_type = None
    if type_raw:
        try:
            slot_type = (SlotType(type_raw) if type_raw in SlotType._value2member_map_
                         else SlotType[type_raw.upper()])
        except (KeyError, ValueError):
            await websocket.close(code=1008, reason="Invalid slot type")
            return

    filters = _filters(floor, slot_type, area_id)
    queue = await availability_events.subscribe()
    try:
        while True:
            db = factory()
            try:
                snapshot = build_dashboard(db, filters).model_dump(mode="json")
            finally:
                db.close()
            await websocket.send_json(snapshot)
            try:
                await asyncio.wait_for(queue.get(), timeout=REFRESH_SECONDS)
            except asyncio.TimeoutError:
                pass
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        await availability_events.unsubscribe(queue)


# ---------------------------------------------------------------------------
# Demo data
# ---------------------------------------------------------------------------

AREA_SPECS = [
    {"name": "Dhanmondi 27", "address": "Road 27, Dhanmondi", "prefix": "D",
     "lat": 23.7465, "lng": 90.3840, "bookable": 27, "maintenance": 2, "occupied": 13},
    {"name": "Gulshan Avenue", "address": "Gulshan 1 Circle", "prefix": "G",
     "lat": 23.7937, "lng": 90.4066, "bookable": 27, "maintenance": 2, "occupied": 14},
    {"name": "Banani Road 11", "address": "Banani Commercial Area", "prefix": "B",
     "lat": 23.7817, "lng": 90.4035, "bookable": 28, "maintenance": 3, "occupied": 14},
    {"name": "Uttara Sector 7", "address": "Rajlakshmi, Uttara", "prefix": "U",
     "lat": 23.8759, "lng": 90.3795, "bookable": 28, "maintenance": 3, "occupied": 14},
]
TYPE_PATTERN = [
    SlotType.CAR, SlotType.CAR, SlotType.BIKE, SlotType.ELECTRIC,
    SlotType.CAR, SlotType.HANDICAP, SlotType.CAR, SlotType.BIKE,
    SlotType.CAR, SlotType.ELECTRIC,
]


def seed(force: bool = False) -> None:
    """Create demo data matching the Figma numbers (110/55/55/10)."""
    init_db()
    with SessionLocal() as db:
        existing = db.scalar(select(func.count()).select_from(ParkingArea)) or 0
        if existing and not force:
            print(f"Database already has {existing} areas; use --force to reset.")
            return
        if force:
            for table in reversed(Base.metadata.sorted_tables):
                db.execute(table.delete())
            db.commit()

        now = utcnow()
        for spec in AREA_SPECS:
            area = ParkingArea(name=spec["name"], address=spec["address"],
                               latitude=spec["lat"], longitude=spec["lng"])
            db.add(area)
            db.flush()

            active_slots: list[Slot] = []
            second_floor = spec["bookable"] - 20
            for floor, count in (("G", 10), ("1", 10), ("2", second_floor)):
                for number in range(1, count + 1):
                    slot_type = TYPE_PATTERN[(number - 1) % len(TYPE_PATTERN)]
                    slot = Slot(
                        code=f"{spec['prefix']}-{floor}-{number:02d}",
                        area_id=area.id, floor=floor, slot_type=slot_type.value,
                        status=SlotStatus.ACTIVE.value,
                    )
                    db.add(slot)
                    active_slots.append(slot)
            db.flush()

            for index, slot in enumerate(active_slots):
                if index % 2 != 0 or index >= spec["occupied"] * 2:
                    continue
                plate = f"DM GA {10 + index:02d}-{3200 + index}"
                booking = Booking(
                    slot_id=slot.id, vehicle_plate=plate,
                    start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1),
                    status=BookingStatus.CONFIRMED.value,
                )
                db.add(booking)
                db.flush()
                if index % 4 == 0:
                    db.add(ParkingSession(
                        booking_id=booking.id, slot_id=slot.id, vehicle_plate=plate,
                        gate="Main gate", entry_at=now - timedelta(minutes=45),
                        status="active",
                    ))

            for number in range(1, spec["maintenance"] + 1):
                db.add(Slot(
                    code=f"{spec['prefix']}-M-{number:02d}", area_id=area.id, floor="G",
                    slot_type=SlotType.CAR.value, status=SlotStatus.MAINTENANCE.value,
                ))

        db.commit()
        print("Seeded 4 areas, 110 bookable slots, 10 maintenance slots, 55 occupied slots.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", action="store_true", help="Add demo data, then exit")
    parser.add_argument("--force", action="store_true", help="Wipe data before seeding")
    args = parser.parse_args()
    if args.seed:
        seed(args.force)
    else:
        import uvicorn
        uvicorn.run(app, host="127.0.0.1", port=8000)

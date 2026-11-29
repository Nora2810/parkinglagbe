"""Tests for Module 1 F3 — all fixtures and cases in one file."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as api
from app.main import (
    AvailabilityFilters,
    AvailabilityState,
    Booking,
    BookingStatus,
    Base,
    DashboardResponse,
    get_db,
    get_session_factory,
    build_dashboard,
    app,
    ParkingArea,
    ParkingSession,
    Slot,
    SlotStatus,
    SlotType,
    utcnow,
)


@pytest.fixture()
def engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db(session_factory) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture()
def client(session_factory) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: session_factory()
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def sample_db(db):
    now = utcnow()
    area_a = ParkingArea(name="Area A", address="Road A")
    area_b = ParkingArea(name="Area B", address="Road B")
    db.add_all([area_a, area_b])
    db.flush()

    slots = [
        Slot(code="A-G-01", area_id=area_a.id, floor="G", slot_type=SlotType.CAR.value),
        Slot(code="A-G-02", area_id=area_a.id, floor="G", slot_type=SlotType.BIKE.value),
        Slot(code="A-1-01", area_id=area_a.id, floor="1", slot_type=SlotType.ELECTRIC.value),
        Slot(code="A-M-01", area_id=area_a.id, floor="G", slot_type=SlotType.CAR.value,
             status=SlotStatus.MAINTENANCE.value),
        Slot(code="B-G-01", area_id=area_b.id, floor="G", slot_type=SlotType.CAR.value),
        Slot(code="B-G-02", area_id=area_b.id, floor="G", slot_type=SlotType.HANDICAP.value),
    ]
    db.add_all(slots)
    db.flush()
    db.add(Booking(
        slot_id=slots[0].id, vehicle_plate="DM GA 11-1111",
        start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1),
        status=BookingStatus.CONFIRMED.value,
    ))
    db.commit()
    return db, now, slots, area_a, area_b


def test_dashboard_counts_exclude_maintenance(sample_db):
    db, now, _, area_a, area_b = sample_db
    snapshot: DashboardResponse = build_dashboard(db, now=now)

    assert snapshot.summary.bookable == 5
    assert snapshot.summary.vacant == 4
    assert snapshot.summary.occupied == 1
    assert snapshot.summary.maintenance == 1
    assert snapshot.summary.area_count == 2

    area_a_dto = next(area for area in snapshot.areas if area.id == area_a.id)
    assert (area_a_dto.bookable, area_a_dto.vacant, area_a_dto.occupied) == (3, 2, 1)
    assert area_a_dto.maintenance == 1
    assert area_a_dto.occupancy_percent == 33

    area_b_dto = next(area for area in snapshot.areas if area.id == area_b.id)
    assert (area_b_dto.vacant, area_b_dto.occupied) == (2, 0)


def test_filters_by_floor_type_and_area(sample_db):
    db, now, _, area_a, area_b = sample_db

    floor_one = build_dashboard(db, AvailabilityFilters(floor="1"), now=now)
    assert [slot.code for slot in floor_one.slots] == ["A-1-01"]
    assert floor_one.summary.bookable == 1

    electric = build_dashboard(db, AvailabilityFilters(slot_type=SlotType.ELECTRIC), now=now)
    assert [slot.code for slot in electric.slots] == ["A-1-01"]

    area_only = build_dashboard(db, AvailabilityFilters(area_id=area_b.id), now=now)
    assert {slot.code for slot in area_only.slots} == {"B-G-01", "B-G-02"}
    assert area_only.summary.area_count == 1

    combined = build_dashboard(
        db,
        AvailabilityFilters(floor="G", slot_type=SlotType.CAR, area_id=area_a.id),
        now=now,
    )
    assert [slot.code for slot in combined.slots] == ["A-G-01", "A-M-01"]
    assert combined.slots[0].state == AvailabilityState.OCCUPIED
    assert combined.slots[1].state == AvailabilityState.MAINTENANCE


def test_booking_status_window_and_open_session_control_occupancy(sample_db):
    db, now, slots, _, _ = sample_db

    future = build_dashboard(db, now=now + timedelta(hours=2))
    assert all(slot.state != AvailabilityState.OCCUPIED for slot in future.slots)

    db.add(Booking(slot_id=slots[1].id, vehicle_plate="DM GA 22-2222",
                   start_at=now - timedelta(hours=1), end_at=now + timedelta(hours=1),
                   status=BookingStatus.CANCELLED.value))
    db.commit()
    cancelled_ignored = build_dashboard(db, now=now)
    assert next(s for s in cancelled_ignored.slots if s.code == "A-G-02").state == AvailabilityState.VACANT

    db.add(ParkingSession(slot_id=slots[2].id, vehicle_plate="DM GA 33-3333",
                          entry_at=now - timedelta(minutes=10), status="active"))
    db.commit()
    with_session = build_dashboard(db, now=now)
    assert next(s for s in with_session.slots if s.code == "A-1-01").state == AvailabilityState.OCCUPIED


def test_rest_endpoints(client, sample_db):
    response = client.get("/api/v1/availability/dashboard", params={"floor": "G", "type": "Car"})
    assert response.status_code == 200
    data = response.json()
    assert all(slot["floor"] == "G" and slot["type"] == "Car" for slot in data["slots"])
    assert data["summary"]["maintenance"] == 1

    areas = client.get("/api/v1/availability/areas")
    assert areas.status_code == 200
    assert len(areas.json()) == 2

    slots = client.get("/api/v1/availability/slots", params={"area_id": 2})
    assert slots.status_code == 200
    assert all(slot["area_id"] == 2 for slot in slots.json())


def test_websocket_pushes_on_connect_and_after_change(client, sample_db, monkeypatch):
    monkeypatch.setattr(api, "REFRESH_SECONDS", 1)

    with client.websocket_connect("/api/v1/availability/ws") as websocket:
        first = websocket.receive_json()
        assert first["summary"]["occupied"] == 1

        response = client.post("/api/v1/availability/notify", json={"reason": "vehicle-exit"})
        assert response.status_code == 200

        second = websocket.receive_json()
        assert second["version"] > first["version"]

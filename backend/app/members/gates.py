"""Nuzhat Tabassum Nora (23201263): Module 3 F1 - gates and the gate-wise vehicle log.

Every vehicle entry and exit is logged at a gate. A gate belongs to a host and
to one parking area. A small car park has one gate used both ways; a larger
one can have separate entry and exit gates (see gate_rules.py for the rules).

Host (manages gates of the areas where they have slots)
    GET    /api/v1/host/gates?area_id=      gates of one area + its layout
    POST   /api/v1/host/gates               add a gate (area, name, kind)
    PUT    /api/v1/host/gates/{id}          rename, change kind, turn on/off
    DELETE /api/v1/host/gates/{id}          only when no attendant uses it and it has no log
    GET    /api/v1/host/gates/{id}/history  the vehicles logged at that gate
                                            ?start=YYYY-MM-DD&end=YYYY-MM-DD (Dhaka days)

Attendant
    GET    /api/v1/attendant/gate-history   same log for the attendant's own gate
                                            (route lives in attendants.py)

Each log row combines what the gate saw with the money rules:
    * stay time from the recorded entry and exit times,
    * overstay minutes after the booking ended (Module 3 F3),
    * the parking fee: the paid pre-booking amount, or hourly rate x started
      hours for a walk-in (an estimate while the vehicle is still inside),
    * the overstay fine from Module 3 F4: the recorded violation, or the
      amount the host's fine rate and grace period would give until it exists.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator

from backend.app.database import get_db, utcnow
from backend.app.members.gate_rules import (
    KIND_LABELS, area_layout, clean_gate_name, dhaka_range, layout_error,
    layout_note, log_row, summarise,
)
from backend.app.members.member_1 import CURRENCY, as_utc, plate_key
from backend.app.members.common_auth import CurrentHost  # moved from member_2.py (common)
from backend.app.members.member_4 import _fine_settings, fine_for, overstay_minutes, sync_fines

router = APIRouter(prefix="/api/v1/host/gates", tags=["module 3 F1: gates"])

LOG_LIMIT = 300
GateKind = Literal["both", "entry", "exit"]


# ---------------------------------------------------------------------------
# Schema (idempotent, called on startup, before the attendants schema)
# ---------------------------------------------------------------------------


def ensure_gate_schema() -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""CREATE TABLE IF NOT EXISTS gates (
            id INT AUTO_INCREMENT PRIMARY KEY, host_id INT NOT NULL, area_id INT NOT NULL,
            name VARCHAR(60) NOT NULL, kind VARCHAR(10) NOT NULL DEFAULT 'both',
            is_active BOOLEAN NOT NULL DEFAULT TRUE, created_at DATETIME NOT NULL,
            UNIQUE KEY ux_gates_name (host_id, area_id, name),
            INDEX ix_gates_area (host_id, area_id),
            FOREIGN KEY (host_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (area_id) REFERENCES parking_areas(id) ON DELETE CASCADE)""")
        # Which gate recorded the entry and the exit of a parking session.
        cursor.execute("""SELECT column_name FROM information_schema.columns
                          WHERE table_schema = DATABASE() AND table_name = 'parking_sessions'""")
        existing = {str(row[0]).lower() for row in cursor.fetchall()}
        for column in ("entry_gate_id", "exit_gate_id"):
            if column not in existing:
                cursor.execute(f"ALTER TABLE parking_sessions ADD COLUMN {column} INT NULL")
                cursor.execute(f"CREATE INDEX ix_sessions_{column} ON parking_sessions ({column})")
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Shared helpers (also used by attendants.py)
# ---------------------------------------------------------------------------


def list_host_gates(cursor, host_id: int, area_id: int | None = None, gate_id: int | None = None) -> list[dict]:
    sql = """SELECT g.id, g.area_id, a.name AS area, g.name, g.kind, g.is_active,
                    (SELECT COUNT(*) FROM parking_sessions p
                      WHERE p.entry_gate_id = g.id OR p.exit_gate_id = g.id) AS log_count
             FROM gates g JOIN parking_areas a ON a.id = g.area_id
             WHERE g.host_id = %s"""
    params: list = [host_id]
    if area_id is not None:
        sql += " AND g.area_id = %s"
        params.append(area_id)
    if gate_id is not None:
        sql += " AND g.id = %s"
        params.append(gate_id)
    cursor.execute(sql + " ORDER BY a.name, g.kind, g.name", tuple(params))
    rows = list(cursor.fetchall())

    cursor.execute("""SELECT t.gate_id, u.full_name FROM attendants t JOIN users u ON u.id = t.user_id
                      WHERE t.host_id = %s AND t.gate_id IS NOT NULL ORDER BY u.full_name""", (host_id,))
    staff: dict[int, list[str]] = {}
    for row in cursor.fetchall():
        staff.setdefault(int(row["gate_id"]), []).append(row["full_name"])

    return [{
        "id": row["id"], "area_id": row["area_id"], "area": row["area"], "name": row["name"],
        "kind": row["kind"], "kind_label": KIND_LABELS.get(row["kind"], row["kind"]),
        "is_active": bool(row["is_active"]), "log_count": int(row["log_count"]),
        "attendants": staff.get(int(row["id"]), []), "attendants_count": len(staff.get(int(row["id"]), [])),
    } for row in rows]


def check_gate_owned(cursor, gate_id: int, host_id: int) -> None:
    """Raise unless the gate belongs to this host (used when assigning an attendant)."""
    cursor.execute("SELECT id FROM gates WHERE id = %s AND host_id = %s", (gate_id, host_id))
    if cursor.fetchone() is None:
        raise HTTPException(status_code=400, detail="Choose one of your own gates.")


def _host_area(cursor, host_id: int, area_id: int) -> dict:
    cursor.execute("""SELECT a.id, a.name FROM parking_areas a
                      WHERE a.id = %s AND EXISTS (SELECT 1 FROM slots s WHERE s.area_id = a.id AND s.host_id = %s)""",
                   (area_id, host_id))
    area = cursor.fetchone()
    if area is None:
        raise HTTPException(status_code=404, detail="You have no slots in this area.")
    return area


def _load_gate(cursor, gate_id: int, host_id: int) -> dict:
    cursor.execute("""SELECT g.id, g.host_id, g.area_id, g.name, g.kind, g.is_active, a.name AS area
                      FROM gates g JOIN parking_areas a ON a.id = g.area_id
                      WHERE g.id = %s AND g.host_id = %s""", (gate_id, host_id))
    gate = cursor.fetchone()
    if gate is None:
        raise HTTPException(status_code=404, detail="Gate not found.")
    return gate


def _other_kinds(cursor, host_id: int, area_id: int, except_id: int | None = None) -> list[str]:
    sql, params = "SELECT kind FROM gates WHERE host_id = %s AND area_id = %s", [host_id, area_id]
    if except_id is not None:
        sql += " AND id <> %s"
        params.append(except_id)
    cursor.execute(sql, tuple(params))
    return [row["kind"] for row in cursor.fetchall()]


def _name_taken(cursor, host_id: int, area_id: int, name: str, except_id: int | None = None) -> bool:
    sql, params = ("SELECT id FROM gates WHERE host_id = %s AND area_id = %s AND LOWER(name) = LOWER(%s)",
                   [host_id, area_id, name])
    if except_id is not None:
        sql += " AND id <> %s"
        params.append(except_id)
    cursor.execute(sql, tuple(params))
    return cursor.fetchone() is not None


# ---------------------------------------------------------------------------
# Gate-wise history (fee calculation + overstay detection combined)
# ---------------------------------------------------------------------------


def _walkin_estimate(cursor, row: dict, until) -> float:
    # Imported here because member_4_payments imports attendants.py, which imports this module.
    from backend.app.members.member_4_payments import _walkin_fee
    return float(_walkin_fee(cursor, {
        "vehicle_plate": row["vehicle_plate"],
        "pkey": plate_key(row["vehicle_plate"]), "slot_type": row["slot_type"],
        "slot_rate": row["slot_rate"], "entry_at": row["entry_at"], "exit_at": until,
    }))


def gate_history(db, cursor, gate: dict, host_id: int, start_utc, end_utc) -> dict:
    """Vehicles whose entry or exit was logged at `gate` inside the date range."""
    sync_fines(cursor)  # a vehicle that just left late gets its fine record now
    db.commit()
    now = utcnow()
    fine_rate, grace = _fine_settings(cursor, host_id)

    def window(column: str) -> tuple[str, list]:
        sql, params = [], []
        if start_utc is not None:
            sql.append(f"{column} >= %s")
            params.append(start_utc)
        if end_utc is not None:
            sql.append(f"{column} < %s")
            params.append(end_utc)
        return "".join(f" AND {part}" for part in sql), params

    entry_sql, entry_params = window("p.entry_at")
    exit_sql, exit_params = window("p.exit_at")
    cursor.execute(f"""
        SELECT p.id, p.booking_id, p.vehicle_plate, p.entry_at, p.exit_at,
               p.entry_gate_id, p.exit_gate_id,
               s.code AS slot_code, s.slot_type, s.hourly_rate AS slot_rate, ar.name AS area,
               b.end_at AS booking_end, d.amount AS booking_fee,
               eg.name AS entry_gate_name, xg.name AS exit_gate_name,
               ue.full_name AS entry_by_name, ux.full_name AS exit_by_name,
               x.id AS fine_id, x.amount AS fine_amount, x.status AS fine_status
        FROM parking_sessions p
        JOIN slots s ON s.id = p.slot_id
        JOIN parking_areas ar ON ar.id = s.area_id
        LEFT JOIN bookings b ON b.id = p.booking_id
        LEFT JOIN prebooking_details d ON d.booking_id = p.booking_id
        LEFT JOIN gates eg ON eg.id = p.entry_gate_id
        LEFT JOIN gates xg ON xg.id = p.exit_gate_id
        LEFT JOIN users ue ON ue.id = p.entry_by
        LEFT JOIN users ux ON ux.id = p.exit_by
        LEFT JOIN violations x ON x.session_id = p.id
        WHERE s.host_id = %s
          AND ((p.entry_gate_id = %s{entry_sql}) OR (p.exit_gate_id = %s{exit_sql}))
        ORDER BY GREATEST(p.entry_at, COALESCE(p.exit_at, p.entry_at)) DESC, p.id DESC
        LIMIT %s""", tuple([host_id, gate["id"], *entry_params, gate["id"], *exit_params, LOG_LIMIT + 1]))
    fetched = list(cursor.fetchall())
    truncated = len(fetched) > LOG_LIMIT

    rows = []
    for row in fetched[:LOG_LIMIT]:
        until = row["exit_at"] or now
        overstay = overstay_minutes(row["booking_end"], until) if row["booking_end"] is not None else 0
        _, expected = fine_for(overstay, fine_rate, grace) if overstay else (0, 0)
        walkin = None if row["booking_id"] is not None else _walkin_estimate(cursor, row, until)
        rows.append(log_row(row, gate["id"], now, start_utc, end_utc,
                            overstay=overstay, expected_fine=expected, walkin_fee=walkin))

    summary = summarise(rows)
    for row in rows:  # datetimes -> timezone-aware UTC for JSON
        for key in ("entry_at", "exit_at", "booking_end"):
            row[key] = as_utc(row[key]) if row[key] is not None else None
    return {
        "gate": {"id": gate["id"], "name": gate["name"], "kind": gate["kind"],
                 "kind_label": KIND_LABELS.get(gate["kind"], gate["kind"]), "area": gate["area"],
                 "is_active": bool(gate["is_active"])},
        "range": {"start": as_utc(start_utc) if start_utc else None, "end": as_utc(end_utc) if end_utc else None},
        "summary": summary, "rows": rows, "truncated": truncated, "limit": LOG_LIMIT,
        "currency": CURRENCY,
        "fine_settings": {"per_hour": float(fine_rate), "grace_minutes": int(grace)},
    }


# ---------------------------------------------------------------------------
# Host endpoints
# ---------------------------------------------------------------------------


class GateIn(BaseModel):
    area_id: int = Field(gt=0)
    name: str
    kind: GateKind = "both"

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return clean_gate_name(value)


class GateUpdate(BaseModel):
    name: str
    kind: GateKind = "both"
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return clean_gate_name(value)


@router.get("")
def list_gates(host: CurrentHost, area_id: int = Query(..., ge=1)) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        area = _host_area(cursor, host["id"], area_id)
        gates = list_host_gates(cursor, host["id"], area_id=area_id)
        kinds = [gate["kind"] for gate in gates]
        return {"area": {"id": area["id"], "name": area["name"]}, "gates": gates,
                "layout": area_layout(kinds), "note": layout_note(kinds), "kinds": KIND_LABELS}
    finally:
        cursor.close()
        db.close()


@router.post("", status_code=201)
def create_gate(payload: GateIn, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _host_area(cursor, host["id"], payload.area_id)
        problem = layout_error(_other_kinds(cursor, host["id"], payload.area_id), payload.kind)
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        if _name_taken(cursor, host["id"], payload.area_id, payload.name):
            raise HTTPException(status_code=409, detail="This area already has a gate with that name.")
        cursor.execute("""INSERT INTO gates (host_id, area_id, name, kind, is_active, created_at)
                          VALUES (%s, %s, %s, %s, TRUE, %s)""",
                       (host["id"], payload.area_id, payload.name, payload.kind, utcnow()))
        db.commit()
        return {"gate": list_host_gates(cursor, host["id"], gate_id=cursor.lastrowid)[0]}
    except HTTPException:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@router.put("/{gate_id}")
def update_gate(gate_id: int, payload: GateUpdate, host: CurrentHost) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        gate = _load_gate(cursor, gate_id, host["id"])
        problem = layout_error(_other_kinds(cursor, host["id"], gate["area_id"], gate_id), payload.kind)
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        if _name_taken(cursor, host["id"], gate["area_id"], payload.name, gate_id):
            raise HTTPException(status_code=409, detail="This area already has a gate with that name.")
        cursor.execute("UPDATE gates SET name = %s, kind = %s, is_active = %s WHERE id = %s",
                       (payload.name, payload.kind, payload.is_active, gate_id))
        db.commit()
        return {"gate": list_host_gates(cursor, host["id"], gate_id=gate_id)[0]}
    except HTTPException:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


@router.delete("/{gate_id}", status_code=204)
def delete_gate(gate_id: int, host: CurrentHost) -> Response:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _load_gate(cursor, gate_id, host["id"])
        gate = list_host_gates(cursor, host["id"], gate_id=gate_id)[0]
        if gate["attendants_count"]:
            raise HTTPException(status_code=409, detail=(
                "An attendant works at this gate. Give them another gate (or remove the account) first."))
        if gate["log_count"]:
            raise HTTPException(status_code=409, detail=(
                "This gate has vehicle log history, so it cannot be deleted. Turn it off instead."))
        cursor.execute("DELETE FROM gates WHERE id = %s", (gate_id,))
        db.commit()
        return Response(status_code=204)
    finally:
        cursor.close()
        db.close()


@router.get("/{gate_id}/history")
def host_gate_history(
    gate_id: int, host: CurrentHost,
    start: str | None = Query(None, max_length=10, description="First day, YYYY-MM-DD (Dhaka time)"),
    end: str | None = Query(None, max_length=10, description="Last day, YYYY-MM-DD (Dhaka time)"),
) -> dict:
    try:
        start_utc, end_utc = dhaka_range(start, end)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        gate = _load_gate(cursor, gate_id, host["id"])
        return gate_history(db, cursor, gate, host["id"], start_utc, end_utc)
    finally:
        cursor.close()
        db.close()

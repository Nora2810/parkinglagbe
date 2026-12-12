"""Rules for parking gates (Module 3 F1) that need no web framework or database.

Keeping them here means the unit tests (backend/tests/test_gates.py) run anywhere.

Gate model
    * A gate belongs to a host and to one parking area (a place with slots).
    * kind "both"  - one gate used for entry and exit (the usual small car park).
      kind "entry" - vehicles only come in here.
      kind "exit"  - vehicles only leave here.
    * An area is either "single" (exactly one both-gate) or "separate"
      (one or more entry gates and exit gates). The two layouts never mix.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

GATE_KINDS = ("both", "entry", "exit")
KIND_LABELS = {"both": "Entry & exit", "entry": "Entry only", "exit": "Exit only"}
GATE_NAME_MAX = 60
DHAKA_OFFSET = timedelta(hours=6)  # Bangladesh time, UTC+6, no daylight saving
MAX_RANGE_DAYS = 366


def clean_gate_name(value) -> str:
    name = " ".join(str(value or "").split())
    if len(name) < 2:
        raise ValueError("Enter a gate name, for example Main Gate.")
    if len(name) > GATE_NAME_MAX:
        raise ValueError(f"The gate name can be at most {GATE_NAME_MAX} characters.")
    return name


def kind_allows(kind: str | None, action: str) -> bool:
    """May a vehicle do `action` ("entry" or "exit") at a gate of this kind?"""
    return kind == "both" or (kind in ("entry", "exit") and kind == action)


def layout_error(other_kinds: list[str], new_kind: str) -> str | None:
    """Why a gate of `new_kind` cannot join an area that already has `other_kinds`."""
    if new_kind == "both" and other_kinds:
        return ("A single entry-and-exit gate can only be added to an area that has no other gate. "
                "Remove the other gates first, or add separate entry and exit gates instead.")
    if new_kind in ("entry", "exit") and "both" in other_kinds:
        return ("This area has a single entry-and-exit gate. Remove it before adding "
                "separate entry and exit gates.")
    return None


def area_layout(kinds: list[str]) -> str:
    if not kinds:
        return "none"
    return "single" if "both" in kinds else "separate"


def layout_note(kinds: list[str]) -> str | None:
    if not kinds:
        return "No gate yet. Add one so attendants can log vehicles in this area."
    if "both" in kinds:
        return None
    if "entry" not in kinds:
        return "There is no entry gate yet. Add one so vehicles can be logged in."
    if "exit" not in kinds:
        return "There is no exit gate yet. Add one so vehicles can be logged out."
    return None


def gate_label(entry_name: str | None, exit_name: str | None) -> str | None:
    """Text stored in parking_sessions.gate: the entry gate, or "entry -> exit" if they differ."""
    if not exit_name or exit_name == entry_name:
        return entry_name
    if not entry_name:
        return exit_name
    return f"{entry_name} \u2192 {exit_name}"[:60]


def parse_day(value: str, label: str = "date") -> date:
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError(f"The {label} must look like 2026-12-31.") from None


def dhaka_range(start: str | None, end: str | None) -> tuple[datetime | None, datetime | None]:
    """Turn two Dhaka calendar days (both inclusive) into a UTC [start, end) window."""
    first = parse_day(start, "start date") if start else None
    last = parse_day(end, "end date") if end else None
    if first and last:
        if last < first:
            raise ValueError("The end date is before the start date.")
        if (last - first).days >= MAX_RANGE_DAYS:
            raise ValueError(f"Choose a range of at most {MAX_RANGE_DAYS} days.")
    start_utc = datetime.combine(first, time.min) - DHAKA_OFFSET if first else None
    end_utc = datetime.combine(last + timedelta(days=1), time.min) - DHAKA_OFFSET if last else None
    return start_utc, end_utc


def in_range(value: datetime | None, start: datetime | None, end: datetime | None) -> bool:
    if value is None:
        return False
    return (start is None or value >= start) and (end is None or value < end)


def stay_minutes(entry_at: datetime, until: datetime) -> int:
    return max(0, int((until - entry_at).total_seconds() // 60))


def _num(value) -> float:
    return round(float(value or 0), 2)


def log_row(row: dict, gate_id: int, now: datetime, start: datetime | None, end: datetime | None, *,
            overstay: int, expected_fine, walkin_fee) -> dict:
    """One vehicle's visit as the gate log shows it, with fee and overstay combined.

    row           a parking_sessions row (UTC datetimes) joined with slot, booking and fine data
    overstay      whole minutes past the booking end (0 for walk-ins and on-time vehicles)
    expected_fine the fine the host's rate would give for that overstay (used until the fine is recorded)
    walkin_fee    hourly rate x started hours for a walk-in (an estimate while it is still parked)
    """
    parked = row["exit_at"] is None
    at_entry = row.get("entry_gate_id") == gate_id
    at_exit = row.get("exit_gate_id") == gate_id
    booked = row.get("booking_id") is not None

    if booked:
        parking_fee, fee_kind, fee_estimate = _num(row.get("booking_fee")), "Pre-booked", False
    else:
        parking_fee, fee_kind, fee_estimate = _num(walkin_fee), "Walk-in", parked

    if row.get("fine_id") is not None:
        fine_amount, fine_status, fine_estimate = _num(row.get("fine_amount")), row.get("fine_status"), False
    elif _num(expected_fine) > 0:
        fine_amount, fine_status, fine_estimate = _num(expected_fine), "expected", True
    else:
        fine_amount, fine_status, fine_estimate = 0.0, None, False
    fine_due = 0.0 if fine_status == "waived" else fine_amount

    until = row["exit_at"] or now
    return {
        "session_id": row["id"],
        "vehicle_plate": row["vehicle_plate"],
        "slot_code": row["slot_code"],
        "area": row["area"],
        "booking_id": row.get("booking_id"),
        "walk_in": not booked,
        "status": "parked" if parked else "completed",
        "at_entry": at_entry,
        "at_exit": at_exit,
        "at_gate": "Entry & exit" if at_entry and at_exit else ("Entry" if at_entry else "Exit"),
        "entry_counted": at_entry and in_range(row["entry_at"], start, end),
        "exit_counted": at_exit and in_range(row["exit_at"], start, end),
        "entry_at": row["entry_at"],
        "exit_at": row["exit_at"],
        "entry_gate": row.get("entry_gate_name"),
        "exit_gate": row.get("exit_gate_name"),
        "entry_by": row.get("entry_by_name"),
        "exit_by": row.get("exit_by_name"),
        "booking_end": row.get("booking_end"),
        "stay_minutes": stay_minutes(row["entry_at"], until),
        "overstay_minutes": overstay,
        "overstaying": parked and booked and overstay > 0,
        "within_grace": overstay > 0 and fine_amount == 0,
        "parking_fee": parking_fee,
        "fee_kind": fee_kind,
        "fee_estimate": fee_estimate,
        "fine_amount": fine_amount,
        "fine_status": fine_status,
        "fine_estimate": fine_estimate,
        "total": round(parking_fee + fine_due, 2),
    }


def summarise(rows: list[dict]) -> dict:
    return {
        "entries": sum(1 for r in rows if r["entry_counted"]),
        "exits": sum(1 for r in rows if r["exit_counted"]),
        "parked_now": sum(1 for r in rows if r["status"] == "parked"),
        "overstays": sum(1 for r in rows if r["overstay_minutes"] > 0),
        "parking_total": round(sum(r["parking_fee"] for r in rows), 2),
        "fine_total": round(sum(0.0 if r["fine_status"] == "waived" else r["fine_amount"] for r in rows), 2),
        "total": round(sum(r["total"] for r in rows), 2),
    }

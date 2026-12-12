"""Gate rules and the gate-wise log row (no database needed). Module 3 F1."""

from datetime import datetime, timedelta

import pytest

from backend.app.members.gate_rules import (
    area_layout, clean_gate_name, dhaka_range, gate_label, in_range, kind_allows,
    layout_error, layout_note, log_row, stay_minutes, summarise,
)

NOW = datetime(2026, 12, 12, 10, 0)


# ---- names, kinds and layouts ---------------------------------------------------------


def test_gate_name_is_tidied_and_checked():
    assert clean_gate_name("  Main   Gate ") == "Main Gate"
    with pytest.raises(ValueError):
        clean_gate_name(" a ")
    with pytest.raises(ValueError):
        clean_gate_name("x" * 61)


@pytest.mark.parametrize("kind,action,allowed", [
    ("both", "entry", True), ("both", "exit", True),
    ("entry", "entry", True), ("entry", "exit", False),
    ("exit", "exit", True), ("exit", "entry", False),
    (None, "entry", False), ("weird", "exit", False),
])
def test_kind_allows(kind, action, allowed):
    assert kind_allows(kind, action) is allowed


def test_a_single_gate_area_has_exactly_one_two_way_gate():
    assert layout_error([], "both") is None
    assert layout_error(["both"], "both") is not None   # only one gate
    assert layout_error(["entry"], "both") is not None  # no mixing
    assert layout_error(["exit", "entry"], "both") is not None


def test_separate_gates_cannot_join_a_single_gate_area():
    assert layout_error(["both"], "entry") is not None
    assert layout_error(["both"], "exit") is not None
    assert layout_error([], "entry") is None
    assert layout_error(["entry"], "exit") is None
    assert layout_error(["entry", "exit"], "entry") is None  # several entry gates are fine


def test_area_layout_and_notes():
    assert area_layout([]) == "none"
    assert area_layout(["both"]) == "single"
    assert area_layout(["entry", "exit"]) == "separate"
    assert "No gate" in layout_note([])
    assert layout_note(["both"]) is None
    assert "exit gate" in layout_note(["entry"])
    assert "entry gate" in layout_note(["exit"])
    assert layout_note(["entry", "exit"]) is None


def test_gate_label_shows_both_gates_only_when_they_differ():
    assert gate_label("Main Gate", None) == "Main Gate"
    assert gate_label("Main Gate", "Main Gate") == "Main Gate"
    assert gate_label("North", "South") == "North \u2192 South"
    assert gate_label(None, "South") == "South"
    assert len(gate_label("A" * 40, "B" * 40)) == 60


# ---- date range -----------------------------------------------------------------------


def test_dhaka_days_become_a_utc_window():
    start, end = dhaka_range("2026-12-10", "2026-12-10")
    assert start == datetime(2026, 12, 9, 18, 0)   # 00:00 Dhaka = 18:00 UTC the day before
    assert end == datetime(2026, 12, 10, 18, 0)    # the end day is included in full


def test_open_ended_ranges():
    assert dhaka_range(None, None) == (None, None)
    start, end = dhaka_range("2026-12-10", None)
    assert start is not None and end is None
    start, end = dhaka_range(None, "2026-12-10")
    assert start is None and end is not None


@pytest.mark.parametrize("start,end", [("10-12-2026", None), ("2026-13-01", None), (None, "nope"),
                                       ("2026-12-11", "2026-12-10"), ("2025-01-01", "2026-12-31")])
def test_bad_ranges_are_rejected(start, end):
    with pytest.raises(ValueError):
        dhaka_range(start, end)


def test_in_range_is_start_inclusive_end_exclusive():
    start, end = datetime(2026, 12, 1), datetime(2026, 12, 2)
    assert in_range(start, start, end)
    assert not in_range(end, start, end)
    assert not in_range(None, start, end)
    assert in_range(datetime(2030, 1, 1), None, None)


def test_stay_minutes_never_goes_negative():
    assert stay_minutes(NOW, NOW + timedelta(minutes=95, seconds=30)) == 95
    assert stay_minutes(NOW, NOW - timedelta(minutes=5)) == 0


# ---- one log row: stay + fee + overstay + fine ----------------------------------------


def session(**extra):
    row = {
        "id": 7, "vehicle_plate": "DHAKA METRO GA 11-1234", "slot_code": "D-101", "area": "Dhanmondi",
        "booking_id": None, "entry_at": NOW - timedelta(hours=2), "exit_at": NOW,
        "entry_gate_id": 1, "exit_gate_id": 1, "entry_gate_name": "Main Gate", "exit_gate_name": "Main Gate",
        "entry_by_name": "Rafi", "exit_by_name": "Rafi", "booking_end": None, "booking_fee": None,
        "fine_id": None, "fine_amount": None, "fine_status": None,
    }
    row.update(extra)
    return row


def test_walk_in_pays_the_walk_in_fee_and_has_no_overstay():
    row = log_row(session(), 1, NOW, None, None, overstay=0, expected_fine=0, walkin_fee=120)
    assert row["walk_in"] and row["fee_kind"] == "Walk-in"
    assert row["parking_fee"] == 120.0 and not row["fee_estimate"]
    assert row["overstay_minutes"] == 0 and row["fine_amount"] == 0 and row["total"] == 120.0
    assert row["stay_minutes"] == 120 and row["status"] == "completed"
    assert row["at_gate"] == "Entry & exit"


def test_a_walk_in_still_inside_gets_an_estimate():
    row = log_row(session(exit_at=None, exit_gate_id=None, exit_gate_name=None), 1, NOW, None, None,
                  overstay=0, expected_fine=0, walkin_fee=120)
    assert row["status"] == "parked" and row["fee_estimate"] is True
    assert row["at_gate"] == "Entry" and row["stay_minutes"] == 120


def test_booked_vehicle_uses_the_prepaid_amount():
    row = log_row(session(booking_id=5, booking_fee=100, booking_end=NOW), 1, NOW, None, None,
                  overstay=0, expected_fine=0, walkin_fee=None)
    assert not row["walk_in"] and row["fee_kind"] == "Pre-booked" and row["parking_fee"] == 100.0
    assert row["total"] == 100.0


def test_overstay_uses_the_recorded_fine_when_it_exists():
    row = log_row(session(booking_id=5, booking_fee=100, booking_end=NOW - timedelta(minutes=70),
                          fine_id=3, fine_amount=100, fine_status="pending"),
                  1, NOW, None, None, overstay=70, expected_fine=50, walkin_fee=None)
    assert row["overstay_minutes"] == 70
    assert row["fine_amount"] == 100.0 and row["fine_status"] == "pending" and not row["fine_estimate"]
    assert row["total"] == 200.0


def test_overstay_without_a_record_yet_shows_the_expected_fine():
    row = log_row(session(booking_id=5, booking_fee=100, booking_end=NOW - timedelta(minutes=70)),
                  1, NOW, None, None, overstay=70, expected_fine=100, walkin_fee=None)
    assert row["fine_status"] == "expected" and row["fine_estimate"] is True
    assert row["fine_amount"] == 100.0 and row["total"] == 200.0


def test_a_waived_fine_is_not_added_to_the_total():
    row = log_row(session(booking_id=5, booking_fee=100, booking_end=NOW - timedelta(minutes=70),
                          fine_id=3, fine_amount=100, fine_status="waived"),
                  1, NOW, None, None, overstay=70, expected_fine=0, walkin_fee=None)
    assert row["fine_amount"] == 100.0 and row["total"] == 100.0


def test_overstay_inside_the_grace_period_costs_nothing():
    row = log_row(session(booking_id=5, booking_fee=100, booking_end=NOW - timedelta(minutes=5)),
                  1, NOW, None, None, overstay=5, expected_fine=0, walkin_fee=None)
    assert row["overstay_minutes"] == 5 and row["within_grace"] is True and row["fine_amount"] == 0
    assert row["total"] == 100.0


def test_a_booked_vehicle_still_inside_past_its_booking_is_overstaying():
    row = log_row(session(booking_id=5, booking_fee=100, exit_at=None, exit_gate_id=None,
                          booking_end=NOW - timedelta(minutes=30)),
                  1, NOW, None, None, overstay=30, expected_fine=50, walkin_fee=None)
    assert row["overstaying"] is True and row["status"] == "parked"


def test_different_entry_and_exit_gates_are_told_apart():
    entry_row = session(entry_gate_id=1, exit_gate_id=2, entry_gate_name="North", exit_gate_name="South")
    assert log_row(entry_row, 1, NOW, None, None, overstay=0, expected_fine=0, walkin_fee=50)["at_gate"] == "Entry"
    assert log_row(entry_row, 2, NOW, None, None, overstay=0, expected_fine=0, walkin_fee=50)["at_gate"] == "Exit"


def test_only_events_inside_the_range_are_counted():
    start, end = NOW - timedelta(hours=1), NOW + timedelta(hours=1)
    row = log_row(session(), 1, NOW, start, end, overstay=0, expected_fine=0, walkin_fee=50)
    assert row["exit_counted"] is True and row["entry_counted"] is False  # entered 2 hours ago


def test_summary_adds_the_rows_up():
    rows = [
        log_row(session(), 1, NOW, None, None, overstay=0, expected_fine=0, walkin_fee=120),
        log_row(session(id=8, booking_id=5, booking_fee=100, booking_end=NOW - timedelta(minutes=70),
                        fine_id=3, fine_amount=100, fine_status="pending"),
                1, NOW, None, None, overstay=70, expected_fine=0, walkin_fee=None),
        log_row(session(id=9, booking_id=6, booking_fee=80, booking_end=NOW - timedelta(minutes=90),
                        fine_id=4, fine_amount=150, fine_status="waived"),
                1, NOW, None, None, overstay=90, expected_fine=0, walkin_fee=None),
        log_row(session(id=10, exit_at=None, exit_gate_id=None), 1, NOW, None, None,
                overstay=0, expected_fine=0, walkin_fee=60),
    ]
    summary = summarise(rows)
    assert summary["entries"] == 4 and summary["exits"] == 3 and summary["parked_now"] == 1
    assert summary["overstays"] == 2
    assert summary["parking_total"] == 360.0     # 120 + 100 + 80 + 60
    assert summary["fine_total"] == 100.0        # the waived 150 is not owed
    assert summary["total"] == 460.0

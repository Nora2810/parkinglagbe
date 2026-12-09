"""Unit tests for Member 1's pure helpers (no database needed).

Run from the project root:  python -m pytest backend/tests -q
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException

from backend.app.members.member_1 import (
    PAYMENT_WINDOW,
    payment_due_at,
    payment_seconds_left,
    billed_hours,
    clean_plate,
    fee_breakdown,
    plate_key,
    validate_duration,
)

START = datetime(2026, 12, 7, 10, 0)


def at(**delta):
    return START + timedelta(**delta)


# ---- Module 1 F1: vehicle registration helpers ------------------------------

def test_clean_plate_uppercases_and_collapses_spaces():
    assert clean_plate("  dhaka   metro-ga 11-1234 ") == "DHAKA METRO-GA 11-1234"


@pytest.mark.parametrize("bad", ["", "A", "AB;DROP", "AB_12", "--", "x" * 31, "A!B", "ঢাকা মেট্রো 11"])
def test_clean_plate_rejects_invalid(bad):
    with pytest.raises(ValueError):
        clean_plate(bad)


def test_plate_key_ignores_case_spaces_and_hyphens():
    assert plate_key("dhaka metro-ga 11-1234") == plate_key("DHAKA-METRO-GA-11-1234") == "DHAKAMETROGA111234"
    assert plate_key("AB 12") != plate_key("AB 13")


# ---- Module 2 F1: fee calculation -------------------------------------------

def test_billed_hours_rounds_up_with_one_hour_minimum():
    assert billed_hours(START, at(minutes=10)) == 1
    assert billed_hours(START, at(hours=1)) == 1
    assert billed_hours(START, at(hours=1, minutes=1)) == 2
    assert billed_hours(START, at(hours=2, minutes=30)) == 3
    assert billed_hours(START, at(hours=24)) == 24


def test_fee_breakdown_totals():
    fee = fee_breakdown("Car", "Car", Decimal("60"), START, at(hours=2, minutes=30))
    assert fee == {
        "vehicle_type": "Car", "slot_type": "Car", "duration_minutes": 150,
        "billed_hours": 3, "hourly_rate": 60.0, "amount": 180.0, "currency": "BDT",
    }


def test_fee_breakdown_keeps_two_decimals():
    fee = fee_breakdown("Bike", "Bike", Decimal("12.345"), START, at(hours=2))
    assert fee["hourly_rate"] == 12.35  # rate is stored to 2 dp, then multiplied
    assert fee["amount"] == 24.70


def test_validate_duration_caps_at_24_hours():
    validate_duration(START, at(hours=24))
    with pytest.raises(HTTPException) as error:
        validate_duration(START, at(hours=24, minutes=1))
    assert error.value.status_code == 422


def test_payment_deadline_is_five_minutes_after_reserving():
    reserved = datetime(2026, 12, 10, 9, 0, 0)
    assert PAYMENT_WINDOW == timedelta(minutes=5)
    assert payment_due_at(reserved) == datetime(2026, 12, 10, 9, 5, 0)


def test_payment_seconds_left_counts_down_and_stops_at_zero():
    reserved = datetime(2026, 12, 10, 9, 0, 0)
    assert payment_seconds_left(reserved, reserved) == 300
    assert payment_seconds_left(reserved, reserved + timedelta(seconds=299, milliseconds=500)) == 1
    assert payment_seconds_left(reserved, reserved + timedelta(minutes=5)) == 0
    assert payment_seconds_left(reserved, reserved + timedelta(hours=1)) == 0

"""Member 2: discount voucher rules (code format, discount maths, when a voucher applies)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.members.member_2_vouchers import (VoucherIn,
                                                   clean_code,
                                                   compute_discount,
                                                   discount_label,
                                                   voucher_problem,
                                                   voucher_state)

NOW = datetime(2026, 12, 12, 10, 0)


def voucher(**overrides):
    base = {"code": "EID25", "host_id": 7, "is_active": 1, "vehicle_types": "",
            "valid_from": NOW - timedelta(days=1), "valid_until": NOW + timedelta(days=1)}
    return {**base, **overrides}


@pytest.mark.parametrize("raw, cleaned", [("eid25", "EID25"), (" new year-10 ", "NEWYEAR-10"), ("ABC", "ABC")])
def test_code_is_tidied(raw, cleaned):
    assert clean_code(raw) == cleaned


@pytest.mark.parametrize("raw", ["", "AB", "A" * 21, "EID#25", "---", "ঈদ২৫"])
def test_bad_codes_are_refused(raw):
    with pytest.raises(ValueError):
        clean_code(raw)


@pytest.mark.parametrize("amount, kind, value, discount, total", [
    ("200", "percent", "10", "20.00", "180.00"),
    ("150", "percent", "33.33", "50.00", "100.00"),   # 49.995 rounds half up
    ("200", "percent", "100", "200.00", "0.00"),
    ("200", "fixed", "50", "50.00", "150.00"),
    ("40", "fixed", "50", "40.00", "0.00"),           # never more than the fee
])
def test_discount_maths(amount, kind, value, discount, total):
    assert compute_discount(Decimal(amount), kind, Decimal(value)) == (Decimal(discount), Decimal(total))


def test_valid_voucher_has_no_problem():
    assert voucher_problem(voucher(), NOW, "Car", 7) is None
    assert voucher_problem(voucher(vehicle_types="Bike,Car"), NOW, "Car", 7) is None


@pytest.mark.parametrize("overrides, vehicle_type, host, text", [
    ({"is_active": 0}, "Car", 7, "not active"),
    ({"valid_from": NOW + timedelta(hours=1)}, "Car", 7, "not valid yet"),
    ({"valid_until": NOW - timedelta(seconds=1)}, "Car", 7, "expired"),
    ({"vehicle_types": "Bike,Electric"}, "Car", 7, "only for Bike, Electric"),
    ({}, "Car", 8, "cannot be used at this parking slot"),      # another host's slot
    ({}, "Car", None, "cannot be used at this parking slot"),   # slot without a host
])
def test_voucher_problems(overrides, vehicle_type, host, text):
    assert text in voucher_problem(voucher(**overrides), NOW, vehicle_type, host)


def test_voucher_state():
    assert voucher_state(voucher(), NOW) == "active"
    assert voucher_state(voucher(is_active=0, valid_until=NOW - timedelta(days=2)), NOW) == "inactive"
    assert voucher_state(voucher(valid_from=NOW + timedelta(days=1), valid_until=NOW + timedelta(days=2)), NOW) == "scheduled"
    assert voucher_state(voucher(valid_until=NOW - timedelta(days=1)), NOW) == "expired"


def form(**overrides):
    base = {"code": "eid25", "discount_type": "percent", "discount_value": "25",
            "valid_from": "2026-12-12T00:00:00+06:00", "valid_until": "2026-12-20T23:59:00+06:00",
            "vehicle_types": ["Car", "Car", "Bike"]}
    return {**base, **overrides}


def test_voucher_form_is_cleaned():
    v = VoucherIn(**form())
    assert v.code == "EID25"
    assert v.valid_from == datetime(2026, 12, 11, 18, 0)  # stored as UTC
    assert v.valid_from.tzinfo is None
    assert v.types_text() == "Bike,Car"
    assert VoucherIn(**form(vehicle_types=[])).types_text() == ""


@pytest.mark.parametrize("overrides", [
    {"discount_value": "0"}, {"discount_value": "-5"}, {"discount_value": "101"},
    {"discount_value": "10.555"}, {"discount_type": "free"},
    {"valid_until": "2026-12-11T00:00:00+06:00"}, {"code": "x"}, {"vehicle_types": ["Truck"]},
])
def test_voucher_form_rejects_bad_values(overrides):
    with pytest.raises(ValidationError):
        VoucherIn(**form(**overrides))


def test_fixed_discount_above_100_is_fine():
    assert VoucherIn(**form(discount_type="fixed", discount_value="250")).discount_value == Decimal("250")


def test_discount_label():
    assert discount_label("percent", Decimal("25.00")) == "25% off"
    assert discount_label("fixed", Decimal("50.50")) == "BDT 50.5 off"


# --- Which slots a voucher works at (Member 2) -------------------------------

def test_voucher_covers_only_its_hosts_picked_slots():
    from backend.app.members.member_2_vouchers import voucher_covers
    assert voucher_covers(7, [], 7, 31)            # no slots picked: all of the host's slots
    assert not voucher_covers(7, [], 8, 31)        # another host's slot
    assert not voucher_covers(7, [], None, 31)     # a slot with no host
    assert voucher_covers(7, [31, 32], 7, 32)
    assert not voucher_covers(7, [31, 32], 7, 33)  # the host's slot, but not one they picked


def test_voucher_problem_with_picked_slots():
    v = voucher(slot_ids=[31])
    assert voucher_problem(v, NOW, "Car", 7, 31) is None
    assert "cannot be used at this parking slot" in voucher_problem(v, NOW, "Car", 7, 40)


def test_voucher_places_for_drivers():
    from backend.app.members.member_2_vouchers import voucher_places
    slots = [
        {"id": 31, "host_id": 7, "code": "D-101", "slot_type": "Car", "floor": "B2", "area_id": 1,
         "area_name": "Dhanmondi", "road_no": "6", "building_name": "Shubastu"},
        {"id": 32, "host_id": 7, "code": "D-102", "slot_type": "Bike", "floor": "G", "area_id": 1,
         "area_name": "Dhanmondi", "road_no": None, "building_name": None},
        {"id": 40, "host_id": 8, "code": "G-101", "slot_type": "Car", "floor": "1", "area_id": 2,
         "area_name": "Gulshan", "road_no": None, "building_name": None},
    ]
    every = voucher_places(voucher(), slots)
    assert [p["code"] for p in every] == ["D-101", "D-102"]          # never the other host's slot
    assert every[0]["address"] == "Dhanmondi · Road 6 · Shubastu"
    assert [p["code"] for p in voucher_places(voucher(slot_ids=[32]), slots)] == ["D-102"]
    assert [p["code"] for p in voucher_places(voucher(vehicle_types="Car"), slots)] == ["D-101"]
    assert voucher_places(voucher(host_id=9), slots) == []


def test_every_vehicle_type_ticked_means_all_types():
    from backend.app.members.member_2_vouchers import split_types
    assert VoucherIn(**form(vehicle_types=["Car", "Bike", "Electric", "Handicap"])).types_text() == ""
    assert split_types("Bike,Car,Electric,Handicap") == []
    assert split_types("Bike,Car") == ["Bike", "Car"]
    assert voucher_problem(voucher(vehicle_types="Bike,Car,Electric,Handicap"), NOW, "Car", 7) is None

"""Pure helpers of the attendants feature (no database needed)."""

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from backend.app.members.attendants import (
    AttendantCreate,
    AttendantUpdate,
    EntryIn,
    clean_bd_mobile,
    overstay_minutes,
    stay_minutes,
)


@pytest.mark.parametrize("raw", ["01712345678", "+8801712345678", "8801712345678",
                                 "017-1234-5678", " 017 1234 5678 ", "(017) 12345678"])
def test_bd_mobile_is_normalised(raw):
    assert clean_bd_mobile(raw) == "01712345678"


@pytest.mark.parametrize("raw", ["0171234567", "017123456789", "01212345678", "1712345678",
                                 "+44 7700 900123", "0171234567a", ""])
def test_bd_mobile_rejects_other_numbers(raw):
    with pytest.raises(ValueError):
        clean_bd_mobile(raw)


def test_create_attendant_validates_and_cleans():
    data = AttendantCreate.model_validate({"full_name": "  Rahim   Mia ", "phone": "+880 1812-345678",
                                           "password": "Guard#2026x", "nid_no": "123 456 7890",
                                           "address": "  Road 2,  Mirpur ", "shift": "Night"})
    assert (data.full_name, data.phone, data.nid_no, data.address, data.shift) == (
        "Rahim Mia", "01812345678", "1234567890", "Road 2, Mirpur", "Night")
    assert AttendantCreate.model_validate({"full_name": "Rahim", "phone": "01812345678",
                                           "password": "Guard#2026x", "address": "  "}).address is None


@pytest.mark.parametrize("bad", [
    {"password": "short"},
    {"password": "x" * 73},
    {"shift": "Weekend"},
    {"nid_no": "12345"},
    {"full_name": " a "},
])
def test_create_attendant_rejects_bad_input(bad):
    base = {"full_name": "Rahim Mia", "phone": "01812345678", "password": "Guard#2026x"}
    with pytest.raises(ValidationError):
        AttendantCreate.model_validate({**base, **bad})


def test_update_keeps_password_when_left_empty():
    base = {"full_name": "Rahim Mia", "phone": "01812345678"}
    assert AttendantUpdate.model_validate({**base, "new_password": ""}).new_password is None
    assert AttendantUpdate.model_validate(base).is_active is True
    with pytest.raises(ValidationError):
        AttendantUpdate.model_validate({**base, "new_password": "short"})


def test_entry_plate_is_tidied():
    assert EntryIn.model_validate({"slot_id": 3, "vehicle_plate": " dhaka  metro ga 11-1234 "}).vehicle_plate         == "DHAKA METRO GA 11-1234"
    with pytest.raises(ValidationError):
        EntryIn.model_validate({"slot_id": 3, "vehicle_plate": "<script>"})


def test_stay_and_overstay_minutes():
    entry = datetime(2026, 12, 10, 9, 0)
    assert stay_minutes(entry, entry + timedelta(minutes=95, seconds=40)) == 95
    end = datetime(2026, 12, 10, 11, 0)
    assert overstay_minutes(end - timedelta(minutes=5), end) == 0
    assert overstay_minutes(end + timedelta(minutes=42), end) == 42
    assert overstay_minutes(end + timedelta(hours=3), None) == 0  # walk-in

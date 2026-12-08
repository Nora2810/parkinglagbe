"""Profile edit rules: name, phone and NID cleaning."""

import pytest
from pydantic import ValidationError

from backend.app.members.profile import ProfileUpdate, clean_phone


def test_profile_update_cleans_values():
    p = ProfileUpdate(full_name="  Humaira   Fairuj ", phone=" 017 1234 5678 ", nid_no="123 456 7890")
    assert p.full_name == "Humaira Fairuj"
    assert p.phone == "017 1234 5678"
    assert p.nid_no == "1234567890"


@pytest.mark.parametrize("nid", [None, "", "   "])
def test_empty_nid_becomes_none(nid):
    assert ProfileUpdate(full_name="Ab", phone="01712345678", nid_no=nid).nid_no is None


@pytest.mark.parametrize("nid", ["12345", "12345678901", "abcdefghij"])
def test_bad_nid_rejected(nid):
    with pytest.raises(ValidationError):
        ProfileUpdate(full_name="Ab", phone="01712345678", nid_no=nid)


@pytest.mark.parametrize("phone", ["+880 1712-345678", "(02) 9123456", "01712345678"])
def test_phone_accepts_common_formats(phone):
    assert clean_phone(phone) == phone


@pytest.mark.parametrize("phone", ["123", "abcdefghij", "0171234567x", "1-2-3-4-5-6"])
def test_phone_rejects_bad_values(phone):
    with pytest.raises(ValueError):
        clean_phone(phone)


def test_name_required():
    with pytest.raises(ValidationError):
        ProfileUpdate(full_name="   ", phone="01712345678")

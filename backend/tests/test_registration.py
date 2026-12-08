"""Sign-up payload rules: NID number and self-service roles."""

import pytest
from pydantic import ValidationError

from backend.app.members.common_auth import RegisterRequest

BASE = {
    "full_name": "Test User",
    "email": "test.user@example.com",
    "phone": "01700000000",
    "password": "LongEnough#2026",
}


@pytest.mark.parametrize("raw, cleaned", [
    ("1234567890", "1234567890"),                  # 10-digit smart card
    ("1234567890123", "1234567890123"),            # 13-digit old card
    ("19901234567890123", "19901234567890123"),    # 17-digit with birth year
    ("123 456 7890", "1234567890"),                # spaces dropped
    ("1234-567-890", "1234567890"),                # dashes dropped
])
def test_nid_accepts_valid_lengths(raw, cleaned):
    assert RegisterRequest(**BASE, nid_no=raw).nid_no == cleaned


@pytest.mark.parametrize("raw", ["123456789", "12345678901", "123456789012345678", "12345abcde", ""])
def test_nid_rejects_bad_values(raw):
    with pytest.raises(ValidationError):
        RegisterRequest(**BASE, nid_no=raw)


def test_nid_is_required():
    with pytest.raises(ValidationError):
        RegisterRequest(**BASE)


def test_role_defaults_to_driver_and_allows_host_only():
    assert RegisterRequest(**BASE, nid_no="1234567890").role == "driver"
    assert RegisterRequest(**BASE, nid_no="1234567890", role="host").role == "host"
    with pytest.raises(ValidationError):
        RegisterRequest(**BASE, nid_no="1234567890", role="admin")

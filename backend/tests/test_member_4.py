"""Unit tests for Member 4's pure helpers (no database needed).

Run from the project root:  python -m pytest backend/tests -q
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.members.member_4 import (
    ReviewIn, TicketIn, TicketUpdate, WaiveRequest,
    fine_for, in_window, overstay_minutes, rating_summary,
)

END = datetime(2026, 12, 7, 12, 0)


# ---- Module 3 F4: fine calculation -----------------------------------------

def test_no_overstay_when_leaving_on_time_or_early():
    assert overstay_minutes(END, END) == 0
    assert overstay_minutes(END, END - timedelta(minutes=5)) == 0


def test_overstay_counts_whole_minutes():
    assert overstay_minutes(END, END + timedelta(minutes=90, seconds=59)) == 90


def test_grace_period_is_free():
    assert fine_for(10, 50, 10) == (0, Decimal("0.00"))


def test_every_started_hour_after_grace_is_charged():
    assert fine_for(11, 50, 10) == (1, Decimal("50.00"))      # 1 chargeable minute
    assert fine_for(70, 50, 10) == (1, Decimal("50.00"))      # exactly 60
    assert fine_for(90, 50, 10) == (2, Decimal("100.00"))     # 80 -> 2 hours
    assert fine_for(125, Decimal("37.50"), 0) == (3, Decimal("112.50"))


def test_waive_needs_a_reason():
    with pytest.raises(ValidationError):
        WaiveRequest(reason="  ")
    assert WaiveRequest(reason="  gate   jam ").reason == "gate jam"


# ---- Module 1 F4: history date filter ---------------------------------------

def test_in_window_bounds():
    assert in_window(END, None, None)
    assert in_window(END, END, END + timedelta(days=1))          # start is inclusive
    assert not in_window(END, None, END)                         # end is exclusive
    assert not in_window(None, None, None)


# ---- Module 2 F4: ratings and tickets ----------------------------------------

def test_rating_must_be_one_to_five():
    with pytest.raises(ValidationError):
        ReviewIn(session_id=1, rating=0)
    with pytest.raises(ValidationError):
        ReviewIn(session_id=1, rating=6)
    assert ReviewIn(session_id=1, rating=5, comment="  ").comment is None


def test_rating_summary():
    assert rating_summary([]) == {"average": None, "count": 0}
    assert rating_summary([5, 4, 4]) == {"average": 4.3, "count": 3}


def test_ticket_validation():
    with pytest.raises(ValidationError):
        TicketIn(category="Fine dispute", subject="Hi", description="too short")
    with pytest.raises(ValidationError):
        TicketIn(category="Something else", subject="Wrong fee", description="I was charged twice today.")
    ticket = TicketIn(category="Incorrect charge", subject="  Wrong   fee ",
                      description="I was charged twice today.")
    assert ticket.subject == "Wrong fee"


def test_ticket_status_values():
    with pytest.raises(ValidationError):
        TicketUpdate(status="closed")
    assert TicketUpdate(status="in_review", response="  ").response is None


# ---- Module 4 F4: payments ---------------------------------------------------

from backend.app.members.member_4_payments import gateway_config, new_tran_id, validation_matches  # noqa: E402

PAYMENT = {"tran_id": "PLB4-ABC", "amount": Decimal("120.00")}


def test_validation_must_match_tran_amount_and_currency():
    ok = {"tran_id": "PLB4-ABC", "amount": "120.00", "currency_type": "BDT", "currency_amount": "120.00"}
    assert validation_matches(ok, PAYMENT)
    assert not validation_matches({**ok, "tran_id": "PLB4-XYZ"}, PAYMENT)
    assert not validation_matches({**ok, "amount": "1.00", "currency_amount": "1.00"}, PAYMENT)
    assert not validation_matches({**ok, "currency_type": "USD"}, PAYMENT)


def test_tran_ids_are_unique_and_tagged():
    a, b = new_tran_id("booking", 4), new_tran_id("booking", 4)
    assert a != b and a.startswith("PLB4-")
    assert new_tran_id("fine", 9).startswith("PLF9-")


def test_gateway_off_without_keys(monkeypatch):
    monkeypatch.delenv("SSLCOMMERZ_STORE_ID", raising=False)
    monkeypatch.delenv("SSLCOMMERZ_STORE_PASSWORD", raising=False)
    assert gateway_config() is None
    monkeypatch.setenv("SSLCOMMERZ_STORE_ID", "abc")
    monkeypatch.setenv("SSLCOMMERZ_STORE_PASSWORD", "abc@ssl")
    monkeypatch.delenv("SSLCOMMERZ_API_BASE", raising=False)
    cfg = gateway_config()
    assert cfg["sandbox"] and cfg["init_url"].startswith("https://sandbox.sslcommerz.com")


from backend.app.members.member_4_payments import active_gateway, shurjopay_outcome  # noqa: E402


def test_shurjopay_outcome():
    ok = {"sp_code": "1000", "customer_order_id": "PLB4-ABC", "amount": 120, "currency": "BDT"}
    assert shurjopay_outcome(ok, PAYMENT) == "success"
    assert shurjopay_outcome({**ok, "sp_code": 1000}, PAYMENT) == "success"
    assert shurjopay_outcome({**ok, "sp_code": "1002"}, PAYMENT) == "cancel"
    assert shurjopay_outcome({**ok, "sp_code": "1001"}, PAYMENT) == "fail"
    assert shurjopay_outcome({**ok, "customer_order_id": "OTHER"}, PAYMENT) == "fail"
    assert shurjopay_outcome({**ok, "amount": 1}, PAYMENT) == "fail"
    assert shurjopay_outcome(None, PAYMENT) == "fail"


def test_gateway_choice(monkeypatch):
    for key in ("PAYMENT_GATEWAY", "SHURJOPAY_USERNAME", "SHURJOPAY_PASSWORD",
                "SSLCOMMERZ_STORE_ID", "SSLCOMMERZ_STORE_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    assert active_gateway() == "shurjopay"  # built-in shurjoPay sandbox account
    monkeypatch.setenv("SHURJOPAY_USERNAME", "sp_sandbox")
    monkeypatch.setenv("SHURJOPAY_PASSWORD", "pyyk97hu&6u6")
    assert active_gateway() == "shurjopay"
    monkeypatch.setenv("PAYMENT_GATEWAY", "sslcommerz")
    assert active_gateway() is None  # asked for SSLCommerz but it has no keys
    monkeypatch.setenv("PAYMENT_GATEWAY", "none")
    assert active_gateway() is None


# ---- Module 2 F4: ratings per finished parking, ticket conversation ---------

from backend.app.members.member_4 import ReviewIn as _ReviewIn, TicketMessageIn, _minutes_between, _side  # noqa: E402


def test_review_needs_a_parking():
    with pytest.raises(ValidationError):
        _ReviewIn(rating=4)
    assert _ReviewIn(session_id=7, rating=4).session_id == 7


def test_ticket_message_cannot_be_blank():
    with pytest.raises(ValidationError):
        TicketMessageIn(body="   ")
    assert TicketMessageIn(body="  thanks  ").body == "thanks"


def test_parking_side_and_duration():
    row = {"driver_id": 3, "host_id": 1}
    assert _side(row, {"id": 3, "role": "driver"}) == "driver_to_host"
    assert _side(row, {"id": 1, "role": "host"}) == "host_to_driver"
    assert _side(row, {"id": 9, "role": "driver"}) is None
    assert _minutes_between(END, END + timedelta(minutes=125)) == 125
    assert _minutes_between(END, None) is None

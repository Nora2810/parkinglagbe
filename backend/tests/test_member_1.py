"""Unit tests for Member 1's pure helpers (no database needed).

Run from the project root:  python -m pytest backend/tests -q
"""

import base64
import re
from datetime import datetime, timedelta
from decimal import Decimal
from email import message_from_bytes

import pytest
from fastapi import HTTPException

from backend.app.members import member_1 as inv  # invoices & PDF receipts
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


# ---- Invoices & PDF receipts -----------------------------------------------

PAID = datetime(2026, 12, 13, 9, 30)  # stored as naive UTC

SAMPLE = {
    "invoice_no": "INV-20261213-00042", "kind": "booking", "ref_id": 12,
    "full_name": "Test Driver", "email": "driver@example.com",
    "vehicle_plate": "DHAKA METRO GA 11-1234", "slot_code": "D-101", "floor": "2",
    "area_name": "Dhanmondi (Road 27)", "booked_start": PAID + timedelta(hours=1),
    "booked_end": PAID + timedelta(hours=3), "entry_at": PAID + timedelta(hours=1, minutes=5),
    "exit_at": None, "parking_fee": Decimal("100.00"), "discount": Decimal("20.00"),
    "voucher_code": "ROSE20", "fines": Decimal("0.00"), "total": Decimal("80.00"),
    "currency": "BDT", "method": "Online", "reference": "SP-123", "paid_at": PAID,
    "created_at": PAID,
}


def test_invoice_number_uses_paid_date_and_padded_id():
    assert inv.invoice_number(42, PAID) == "INV-20261213-00042"
    assert inv.invoice_number(123456, PAID) == "INV-20261213-123456"
    assert re.match(inv.INVOICE_NO_PATTERN, inv.invoice_number(7, PAID))


def test_amounts_for_each_kind_of_payment():
    assert inv.invoice_amounts("booking", "150") == {
        "parking_fee": Decimal("150.00"), "discount": Decimal("0.00"),
        "fines": Decimal("0.00"), "total": Decimal("150.00")}
    assert inv.invoice_amounts("fine", 60)["fines"] == Decimal("60.00")
    assert inv.invoice_amounts("fine", 60)["parking_fee"] == Decimal("0.00")
    with_voucher = inv.invoice_amounts("booking", "80", {"original_amount": 100, "discount_amount": 20})
    assert with_voucher["parking_fee"] - with_voucher["discount"] == with_voucher["total"] == Decimal("80.00")


def test_only_new_payments_are_emailed():
    now = PAID + timedelta(minutes=5)
    assert inv.email_status_for_new(PAID, now) == "pending"
    assert inv.email_status_for_new(PAID - timedelta(hours=2), now) == "skipped"


def test_times_are_shown_in_bangladesh_time():
    assert inv.fmt_local(PAID) == "13 Dec 2026, 03:30 PM"
    assert inv.fmt_local(None) == "-"
    assert inv.fmt_money(Decimal("1234.5")) == "BDT 1,234.50"


def test_pdf_strings_are_escaped_and_never_break_the_file():
    assert inv.pdf_string("a(b)c\\") == b"(a\\(b\\)c\\\\)"
    assert inv.pdf_string("line\nbreak") == b"(line break)"
    assert inv.pdf_string("নাম") == b"(???)"          # not in the PDF font: replaced, no crash


def test_text_width_right_aligns_by_font_metrics():
    assert inv.text_width("0", 10) == 5.56
    assert inv.text_width("W", 10, bold=True) > inv.text_width("i", 10, bold=True)


def test_invoice_pdf_is_a_valid_single_page_pdf_with_the_details():
    pdf = inv.build_invoice_pdf(SAMPLE)
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    for text in (b"INV-20261213-00042", b"DHAKA METRO GA 11-1234", b"D-101", b"BDT 100.00",
                 b"- BDT 20.00", b"BDT 80.00", b"Online", b"Not exited yet", b"Fines"):
        assert text in pdf
    # The cross-reference table points at every object.
    xref_at = int(pdf.rsplit(b"startxref", 1)[1].split()[0])
    assert pdf[xref_at:].startswith(b"xref")
    for offset in re.findall(rb"(\d{10}) 00000 n", pdf):
        assert re.match(rb"\d+ 0 obj", pdf[int(offset):])


def test_receipt_email_has_text_and_the_pdf_attached():
    pdf = inv.build_invoice_pdf(SAMPLE)
    message = inv.build_receipt_email(SAMPLE, pdf, "receipts@example.com")
    assert message["To"] == "Test Driver <driver@example.com>"
    assert "INV-20261213-00042" in message["Subject"]
    parsed = message_from_bytes(base64.urlsafe_b64decode(
        base64.urlsafe_b64encode(message.as_bytes())))  # what the Gmail API receives
    parts = [p for p in parsed.walk() if p.get_filename()]
    assert parts[0].get_filename() == "INV-20261213-00042.pdf"
    assert parts[0].get_payload(decode=True) == pdf


def test_gmail_is_off_until_every_setting_is_present(monkeypatch):
    for key in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN", "GMAIL_SENDER"):
        monkeypatch.setenv(key, "x")
    assert inv.gmail_config() is not None
    monkeypatch.setenv("GMAIL_REFRESH_TOKEN", "")
    assert inv.gmail_config() is None


def test_gmail_send_gets_a_token_then_posts_the_raw_message(monkeypatch):
    calls = []

    class Reply:
        def __init__(self, status, data):
            self.status_code, self._data = status, data

        def json(self):
            return self._data

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        if url == inv.GOOGLE_TOKEN_URL:
            return Reply(200, {"access_token": "tok", "expires_in": 3600})
        return Reply(200, {"id": "gmail-1"})

    monkeypatch.setattr(inv.httpx, "post", fake_post)
    monkeypatch.setitem(inv._token_cache, "value", None)
    cfg = {"GMAIL_CLIENT_ID": "id", "GMAIL_CLIENT_SECRET": "secret",
           "GMAIL_REFRESH_TOKEN": "refresh", "GMAIL_SENDER": "receipts@example.com"}
    message = inv.build_receipt_email(SAMPLE, b"%PDF-1.4 test", cfg["GMAIL_SENDER"])
    assert inv.gmail_send(cfg, message) == "gmail-1"
    assert calls[0][1]["data"]["grant_type"] == "refresh_token"
    assert calls[1][0] == inv.GMAIL_SEND_URL
    assert calls[1][1]["headers"]["Authorization"] == "Bearer tok"
    sent = message_from_bytes(base64.urlsafe_b64decode(calls[1][1]["json"]["raw"]))
    assert sent["Subject"] == message["Subject"]

"""Md Mursalin Biswas Shishir (23201568): Module 4 F4 - Payment & Payment History.

Drivers pay by Card or Online (incl. bKash) through a payment gateway sandbox:
shurjoPay or SSLCommerz (PAYMENT_GATEWAY in backend/.env picks one). Cash is
recorded by the attendant at exit.

Driver
    POST /api/v1/payments/start                 start a Card/Online payment for a pre-booking
                                                or a fine -> {"gateway_url": ...}; the browser
                                                goes there. gateway_url is null when SSLCommerz
                                                is not configured (the old simulated payment
                                                is used instead, so the app still works).
    GET  /api/v1/payments/mine                  my payment history (?method=&status=&date_from=&date_to=)
    GET  /api/v1/payments/tran/{tran_id}        one of my payments (the result page uses it)

SSLCommerz (called by the gateway, not by our pages)
    POST /api/v1/payments/sslcommerz/success    customer comes back after paying
    POST /api/v1/payments/sslcommerz/fail       payment failed
    POST /api/v1/payments/sslcommerz/cancel     customer cancelled
    POST /api/v1/payments/sslcommerz/ipn        server-to-server status callback
    Every success / IPN is checked with SSLCommerz's validation API (val_id,
    amount, currency, tran_id) before anything is marked paid, so a forged
    form post cannot confirm a booking.

Attendant (walk-in cash at entry; remaining balance and fines at exit)
    GET  /api/v1/payments/attendant/dues        vehicles that left in the last 24 hours and
                                                still owe money: remaining walk-in balance, fines
    POST /api/v1/payments/attendant/cash/{session_id}   record the cash received

Walk-ins pay their estimated fee in cash at entry. If actual parking costs more than the
upfront amount, only the remaining balance is due at exit.

shurjoPay (called by the gateway)
    GET/POST /api/v1/payments/shurjopay/return  customer comes back (?order_id=<shurjoPay id>);
                                                the payment is checked with shurjoPay's
                                                verification API before it counts.

Settings (backend/.env)
    PAYMENT_GATEWAY=shurjopay | sslcommerz           which gateway to use (empty = shurjoPay;
                                                     none = simulated)
    SHURJOPAY_USERNAME, SHURJOPAY_PASSWORD,
    SHURJOPAY_PREFIX, SHURJOPAY_API                  default to the shurjoPay public sandbox:
                                                     sp_sandbox / pyyk97hu&6u6 /
                                                     NOK / https://sandbox.shurjopayment.com
    SSLCOMMERZ_STORE_ID, SSLCOMMERZ_STORE_PASSWORD   from the sandbox registration email
    SSLCOMMERZ_SANDBOX=true                          false only for a real live store
    PUBLIC_BASE_URL (optional)                       e.g. http://127.0.0.1:8000; used to build
                                                     the callback URLs. Defaults to the URL the
                                                     request came in on.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from backend.app.database import get_db, utcnow
from backend.app.members.attendants import CurrentAttendant
from backend.app.members.common_auth import CurrentDriver
from backend.app.members.member_1 import (
    CURRENCY, DEFAULT_RATES, VIEW_SELECT, _legacy_fee, as_utc, billed_hours,
    lookup_rate, mark_booking_paid, payment_due_at, plate_key,
)
from backend.app.members.member_3 import find_booking_conflict, normalize_datetime
from backend.app.members.member_4 import SESSION_DRIVER, SESSION_PLATE_KEY, money, sync_fines

logger = logging.getLogger(__name__)

payments_router = APIRouter(prefix="/api/v1/payments", tags=["member 4: payments"])

RESULT_PAGE = "/members/member_4/payment-result.html"
DUES_WINDOW = timedelta(hours=24)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def ensure_payments_schema() -> None:
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("""CREATE TABLE IF NOT EXISTS payments (
            id INT AUTO_INCREMENT PRIMARY KEY, tran_id VARCHAR(40) NOT NULL UNIQUE,
            user_id INT NULL, kind VARCHAR(10) NOT NULL, ref_id INT NOT NULL,
            amount DECIMAL(10,2) NOT NULL, currency VARCHAR(3) NOT NULL DEFAULT 'BDT',
            method VARCHAR(10) NOT NULL, gateway VARCHAR(12) NOT NULL,
            status VARCHAR(12) NOT NULL DEFAULT 'initiated',
            val_id VARCHAR(60) NULL, bank_tran_id VARCHAR(80) NULL, card_type VARCHAR(60) NULL,
            note VARCHAR(255) NULL, recorded_by INT NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, paid_at DATETIME NULL,
            INDEX ix_payments_user (user_id, created_at), INDEX ix_payments_ref (kind, ref_id))""")
        db.commit()
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# SSLCommerz client
# ---------------------------------------------------------------------------


def gateway_config() -> dict | None:
    store_id = os.getenv("SSLCOMMERZ_STORE_ID", "").strip()
    password = os.getenv("SSLCOMMERZ_STORE_PASSWORD", "").strip()
    if not store_id or not password:
        return None
    sandbox = os.getenv("SSLCOMMERZ_SANDBOX", "true").strip().lower() not in ("0", "false", "no")
    host = "https://sandbox.sslcommerz.com" if sandbox else "https://securepay.sslcommerz.com"
    host = os.getenv("SSLCOMMERZ_API_BASE", "").strip().rstrip("/") or host  # tests only
    return {"store_id": store_id, "store_passwd": password, "sandbox": sandbox,
            "init_url": f"{host}/gwprocess/v4/api.php",
            "validate_url": f"{host}/validator/api/validationserverAPI.php"}


def new_tran_id(kind: str, ref_id: int) -> str:
    return f"PL{kind[0].upper()}{ref_id}-{secrets.token_hex(5).upper()}"


def public_base(request: Request) -> str:
    return (os.getenv("PUBLIC_BASE_URL") or str(request.base_url)).rstrip("/")


def init_session(cfg: dict, *, tran_id: str, amount: Decimal, base: str, customer: dict,
                 product: str, method: str) -> str:
    """Create an SSLCommerz session; returns the GatewayPageURL."""
    callback = f"{base}/api/v1/payments/sslcommerz"
    data = {
        "store_id": cfg["store_id"], "store_passwd": cfg["store_passwd"],
        "total_amount": f"{amount:.2f}", "currency": CURRENCY, "tran_id": tran_id,
        "success_url": f"{callback}/success", "fail_url": f"{callback}/fail",
        "cancel_url": f"{callback}/cancel", "ipn_url": f"{callback}/ipn",
        "cus_name": customer["full_name"], "cus_email": customer["email"],
        "cus_phone": customer.get("phone") or "01700000000",
        "cus_add1": "Dhaka", "cus_city": "Dhaka", "cus_postcode": "1000", "cus_country": "Bangladesh",
        "shipping_method": "NO", "num_of_item": 1,
        "product_name": product, "product_category": "Parking", "product_profile": "non-physical-goods",
        "value_a": method,
    }
    # Card -> card options first; Online -> mobile banking (bKash etc.) and internet banking.
    data["multi_card_name"] = ("visacard,mastercard,amexcard,othercard" if method == "Card"
                               else "mobilebank,internetbank")
    try:
        response = httpx.post(cfg["init_url"], data=data, timeout=30)
        body = response.json()
    except Exception as exc:
        logger.exception("SSLCommerz session init failed")
        raise HTTPException(status_code=502, detail="Could not reach the payment gateway. Try again.") from exc
    if str(body.get("status", "")).upper() != "SUCCESS" or not body.get("GatewayPageURL"):
        reason = body.get("failedreason") or "The payment gateway refused the request."
        raise HTTPException(status_code=502, detail=f"Payment gateway: {reason}")
    return body["GatewayPageURL"]


def validate_payment(cfg: dict, val_id: str) -> dict | None:
    """Ask SSLCommerz whether val_id is a real, valid payment."""
    try:
        response = httpx.get(cfg["validate_url"], timeout=30, params={
            "val_id": val_id, "store_id": cfg["store_id"], "store_passwd": cfg["store_passwd"],
            "format": "json"})
        body = response.json()
    except Exception:
        logger.exception("SSLCommerz validation failed")
        return None
    return body if str(body.get("status", "")).upper() in ("VALID", "VALIDATED") else None


def validation_matches(result: dict, payment: dict) -> bool:
    """The validated payment must be ours, for the right amount, in BDT."""
    if result.get("tran_id") != payment["tran_id"]:
        return False
    currency = result.get("currency_type") or result.get("currency") or CURRENCY
    amount = result.get("currency_amount") if currency == CURRENCY else None
    amount = amount or result.get("amount")
    try:
        return currency == CURRENCY and money(amount) == money(payment["amount"])
    except Exception:
        return False


# ---------------------------------------------------------------------------
# shurjoPay client
# ---------------------------------------------------------------------------


# shurjoPay's public sandbox account (no sign-up, no real money). Used when
# backend/.env has no shurjoPay login, so Card/Online payments always go
# through the shurjoPay gateway instead of the simulated payment.
SHURJOPAY_SANDBOX_USERNAME = "sp_sandbox"
SHURJOPAY_SANDBOX_PASSWORD = "pyyk97hu&6u6"
SHURJOPAY_SANDBOX_API = "https://sandbox.shurjopayment.com"


def shurjopay_config() -> dict | None:
    username = os.getenv("SHURJOPAY_USERNAME", "").strip()
    password = os.getenv("SHURJOPAY_PASSWORD", "").strip().strip('"')
    if not username and not password:
        username, password = SHURJOPAY_SANDBOX_USERNAME, SHURJOPAY_SANDBOX_PASSWORD
    if not username or not password:
        return None
    base = (os.getenv("SHURJOPAY_API", "").strip() or SHURJOPAY_SANDBOX_API).rstrip("/")
    return {"username": username, "password": password, "base": base,
            "prefix": os.getenv("SHURJOPAY_PREFIX", "").strip() or "NOK",
            "sandbox": "sandbox" in base or "127.0.0.1" in base or "localhost" in base}


def active_gateway() -> str | None:
    """'shurjopay', 'sslcommerz' or None (simulated)."""
    wanted = os.getenv("PAYMENT_GATEWAY", "").strip().lower()
    if wanted == "shurjopay":
        return "shurjopay" if shurjopay_config() else None
    if wanted == "sslcommerz":
        return "sslcommerz" if gateway_config() else None
    if wanted in ("none", "simulated", "off"):
        return None
    if shurjopay_config():
        return "shurjopay"
    return "sslcommerz" if gateway_config() else None


def _sp_post(cfg: dict, path: str, payload: dict, token: dict | None = None):
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"{token.get('token_type') or 'Bearer'} {token['token']}"
    response = httpx.post(f"{cfg['base']}/api/{path}", json=payload, headers=headers, timeout=30)
    return response.json()


def shurjopay_token(cfg: dict) -> dict:
    try:
        body = _sp_post(cfg, "get_token", {"username": cfg["username"], "password": cfg["password"]})
    except Exception as exc:
        logger.exception("shurjoPay token request failed")
        raise HTTPException(status_code=502, detail="Could not reach shurjoPay. Try again.") from exc
    if not body.get("token"):
        raise HTTPException(status_code=502, detail=f"shurjoPay: {body.get('message') or 'login failed'}")
    return body


def shurjopay_init(cfg: dict, *, tran_id: str, amount: Decimal, base: str, customer: dict,
                   client_ip: str) -> tuple[str, str]:
    """Create a shurjoPay payment; returns (checkout_url, shurjoPay order id)."""
    token = shurjopay_token(cfg)
    back = f"{base}/api/v1/payments/shurjopay/return"
    payload = {
        "prefix": cfg["prefix"], "token": token["token"], "store_id": token.get("store_id"),
        "return_url": back, "cancel_url": back, "amount": float(amount), "order_id": tran_id,
        "currency": CURRENCY, "customer_name": customer["full_name"],
        "customer_address": "Dhaka", "customer_email": customer["email"],
        "customer_phone": customer.get("phone") or "01700000000", "customer_city": "Dhaka",
        "customer_post_code": "1000", "customer_country": "Bangladesh", "client_ip": client_ip,
        "value1": tran_id,
    }
    try:
        body = _sp_post(cfg, "secret-pay", payload, token)
    except Exception as exc:
        logger.exception("shurjoPay secret-pay failed")
        raise HTTPException(status_code=502, detail="Could not reach shurjoPay. Try again.") from exc
    if not body.get("checkout_url") or not body.get("sp_order_id"):
        reason = body.get("message") or body.get("sp_message") or "The payment could not be started."
        raise HTTPException(status_code=502, detail=f"shurjoPay: {reason}")
    return body["checkout_url"], body["sp_order_id"]


def shurjopay_verify(cfg: dict, sp_order_id: str) -> dict | None:
    """shurjoPay's record of a payment (or None if it cannot be read)."""
    try:
        body = _sp_post(cfg, "verification", {"order_id": sp_order_id}, shurjopay_token(cfg))
    except Exception:
        logger.exception("shurjoPay verification failed")
        return None
    if isinstance(body, list):
        body = body[0] if body else None
    return body if isinstance(body, dict) else None


def shurjopay_outcome(result: dict | None, payment: dict) -> str:
    """'success' only for sp_code 1000 with our order id and the right amount."""
    if not result:
        return "fail"
    code = str(result.get("sp_code", "")).strip()
    if code == "1002":
        return "cancel"
    if code != "1000":
        return "fail"
    ours = result.get("customer_order_id") or result.get("value1")
    try:
        amount_ok = money(result.get("amount")) == money(payment["amount"])
    except Exception:
        amount_ok = False
    currency_ok = str(result.get("currency") or CURRENCY).upper() == CURRENCY
    return "success" if ours == payment["tran_id"] and amount_ok and currency_ok else "fail"


# ---------------------------------------------------------------------------
# What is being paid
# ---------------------------------------------------------------------------


class StartPayment(BaseModel):
    kind: Literal["booking", "fine"]
    ref_id: int = Field(gt=0)
    method: Literal["Card", "Online"]


def _booking_due(cursor, booking_id: int, user_id: int) -> tuple[Decimal, str]:
    """Amount of an unpaid pre-booking of this driver (adds the fee row if missing)."""
    cursor.execute(VIEW_SELECT + """ JOIN booking_owners o ON o.booking_id = b.id
                   WHERE b.id = %s AND o.user_id = %s""", (booking_id, user_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if row["status"] == "confirmed" or row["payment_status"] == "paid":
        raise HTTPException(status_code=409, detail="This booking is already paid and confirmed.")
    if row["status"] != "pending":
        raise HTTPException(status_code=409, detail="Only pending bookings can be paid.")
    if row["reserved_at"] is not None and utcnow() >= payment_due_at(row["reserved_at"]):
        raise HTTPException(status_code=409, detail=(
            "You did not pay within 5 minutes, so this booking was cancelled. Please book again."))
    if row["start_at"] <= utcnow():
        raise HTTPException(status_code=409, detail="This booking's start time has passed.")
    if row["has_details"] is not None:
        return money(row["amount"]), row["slot_code"]
    fee = _legacy_fee(cursor, row, user_id)
    if fee is None:
        raise HTTPException(status_code=409, detail=(
            "Register this vehicle under My vehicles (and make sure the host has set a rate) first."))
    cursor.execute("""SELECT id FROM vehicles WHERE plate_key = %s AND user_id = %s
                      AND approval_status = 'approved'""", (plate_key(row["vehicle_plate"]), user_id))
    vehicle = cursor.fetchone()
    cursor.execute("""INSERT INTO prebooking_details (booking_id, vehicle_id, vehicle_type, slot_type,
                         hourly_rate, billed_hours, amount, created_at)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                   (booking_id, vehicle["id"] if vehicle else None, fee["vehicle_type"], fee["slot_type"],
                    fee["hourly_rate"], fee["billed_hours"], fee["amount"], utcnow()))
    return money(fee["amount"]), row["slot_code"]


def _fine_due(cursor, violation_id: int, user_id: int) -> Decimal:
    cursor.execute("SELECT status, amount FROM violations WHERE id = %s AND user_id = %s",
                   (violation_id, user_id))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Fine not found.")
    if row["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"This fine is already {row['status']}.")
    return money(row["amount"])


def record_payment(cursor, *, tran_id: str, user_id: int | None, kind: str, ref_id: int,
                   amount: Decimal, method: str, gateway: str, status: str,
                   recorded_by: int | None = None, note: str | None = None) -> None:
    now = utcnow()
    cursor.execute("""INSERT INTO payments (tran_id, user_id, kind, ref_id, amount, currency, method,
                         gateway, status, note, recorded_by, created_at, updated_at, paid_at)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                   (tran_id, user_id, kind, ref_id, amount, CURRENCY, method, gateway, status, note,
                    recorded_by, now, now, now if status == "paid" else None))


def _apply_paid(cursor, payment: dict) -> tuple[str, str | None]:
    """Give the customer what they paid for. Returns (payment status, note)."""
    kind, ref_id, method, tran_id = payment["kind"], payment["ref_id"], payment["method"], payment["tran_id"]
    if kind == "fine":
        cursor.execute("""UPDATE violations SET status = 'paid', payment_method = %s, transaction_ref = %s,
                          paid_at = %s WHERE id = %s AND status = 'pending'""",
                       (method, tran_id, utcnow(), ref_id))
        if cursor.rowcount == 0:
            return "refund_due", "The fine was no longer pending (waived or paid). Refund needed."
        return "paid", None
    # Booking pre-payment.
    cursor.execute("SELECT id, slot_id, start_at, end_at, status FROM bookings WHERE id = %s FOR UPDATE",
                   (ref_id,))
    booking = cursor.fetchone()
    if booking is None:
        return "refund_due", "The booking no longer exists. Refund needed."
    if booking["status"] == "cancelled":
        # The 5-minute hold ran out while the customer was on the gateway page.
        # Bring the booking back if nobody has taken the slot since.
        if booking["start_at"] > utcnow() and not find_booking_conflict(
                cursor, booking["slot_id"], booking["start_at"], booking["end_at"], booking["id"]):
            cursor.execute("UPDATE bookings SET status = 'pending', updated_at = %s WHERE id = %s",
                           (utcnow(), ref_id))
        else:
            return "refund_due", "The booking had expired and the slot was taken. Refund needed."
    elif booking["status"] != "pending":
        return "refund_due", f"The booking was already {booking['status']}. Refund needed."
    mark_booking_paid(cursor, ref_id, method, tran_id)
    return "paid", None


# ---------------------------------------------------------------------------
# Driver: start a payment
# ---------------------------------------------------------------------------


@payments_router.post("/start")
def start_payment(payload: StartPayment, request: Request, user: CurrentDriver) -> dict:
    gateway = active_gateway()
    if gateway is None:
        # Not configured: the pages fall back to the simulated payment routes.
        return {"gateway_url": None, "mode": "simulated"}
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        if payload.kind == "booking":
            amount, slot_code = _booking_due(cursor, payload.ref_id, user["id"])
            product = f"Parking booking #{payload.ref_id} (slot {slot_code})"
        else:
            amount = _fine_due(cursor, payload.ref_id, user["id"])
            product = f"Overstay fine #{payload.ref_id}"
        tran_id = new_tran_id(payload.kind, payload.ref_id)
        gateway_ref = None
        if gateway == "shurjopay":
            cfg = shurjopay_config()
            url, gateway_ref = shurjopay_init(
                cfg, tran_id=tran_id, amount=amount, base=public_base(request), customer=user,
                client_ip=(request.client.host if request.client else "127.0.0.1"))
        else:
            cfg = gateway_config()
            url = init_session(cfg, tran_id=tran_id, amount=amount, base=public_base(request),
                               customer=user, product=product, method=payload.method)
        record_payment(cursor, tran_id=tran_id, user_id=user["id"], kind=payload.kind,
                       ref_id=payload.ref_id, amount=amount, method=payload.method,
                       gateway=gateway, status="initiated")
        if gateway_ref:  # shurjoPay sends back its own id; remember which payment it is
            cursor.execute("UPDATE payments SET val_id = %s WHERE tran_id = %s", (gateway_ref, tran_id))
        db.commit()
        return {"gateway_url": url, "gateway": gateway,
                "mode": "sandbox" if cfg["sandbox"] else "live", "tran_id": tran_id}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# SSLCommerz callbacks
# ---------------------------------------------------------------------------


async def _form(request: Request) -> dict:
    try:
        form = await request.form()
        return {k: str(v) for k, v in form.items()}
    except Exception:
        return {}


def _settle(where: str, key: str, verify) -> tuple[str, str]:
    """Settle one initiated payment, found by `where` = key.

    verify(payment) -> (outcome, proof): outcome is 'success', 'fail' or 'cancel';
    proof holds val_id / bank_tran_id / card_type for a verified success.
    Returns (our tran_id, new status).
    """
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(f"SELECT * FROM payments WHERE {where} = %s FOR UPDATE", (key,))
        payment = cursor.fetchone()
        if payment is None:
            return "", "unknown"
        if payment["status"] != "initiated":
            return payment["tran_id"], payment["status"]  # already settled (return + IPN)
        outcome, proof = verify(payment)
        now = utcnow()
        if outcome != "success":
            status = "cancelled" if outcome == "cancel" else "failed"
            note = None if outcome == "cancel" else "The payment gateway did not confirm this payment."
            cursor.execute("UPDATE payments SET status = %s, note = %s, updated_at = %s WHERE id = %s",
                           (status, note, now, payment["id"]))
            db.commit()
            return payment["tran_id"], status
        status, note = _apply_paid(cursor, payment)
        cursor.execute("""UPDATE payments SET status = %s, note = %s, val_id = %s, bank_tran_id = %s,
                             card_type = %s, paid_at = %s, updated_at = %s WHERE id = %s""",
                       (status, note, proof.get("val_id"), proof.get("bank_tran_id"),
                        proof.get("card_type"), now, now, payment["id"]))
        db.commit()
        return payment["tran_id"], status
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()


def _finish(tran_id: str, val_id: str | None, outcome: str) -> str:
    """SSLCommerz: settle by our tran_id; a success must pass the validation API."""
    def verify(payment):
        if outcome != "success":
            return outcome, {}
        cfg = gateway_config()
        result = validate_payment(cfg, val_id) if cfg and val_id else None
        if result is None or not validation_matches(result, payment):
            return "fail", {}
        return "success", {"val_id": val_id, "bank_tran_id": result.get("bank_tran_id"),
                           "card_type": result.get("card_type")}
    return _settle("tran_id", tran_id, verify)[1]


def _back_to_site(tran_id: str, status: str) -> RedirectResponse:
    return RedirectResponse(f"{RESULT_PAGE}?tran_id={tran_id}&status={status}", status_code=303)


@payments_router.post("/sslcommerz/success", include_in_schema=False)
async def gateway_success(request: Request):
    data = await _form(request)
    tran_id = data.get("tran_id", "")
    status = _finish(tran_id, data.get("val_id"), "success") if tran_id else "unknown"
    return _back_to_site(tran_id, status)


@payments_router.post("/sslcommerz/fail", include_in_schema=False)
async def gateway_fail(request: Request):
    data = await _form(request)
    tran_id = data.get("tran_id", "")
    return _back_to_site(tran_id, _finish(tran_id, None, "fail") if tran_id else "unknown")


@payments_router.post("/sslcommerz/cancel", include_in_schema=False)
async def gateway_cancel(request: Request):
    data = await _form(request)
    tran_id = data.get("tran_id", "")
    return _back_to_site(tran_id, _finish(tran_id, None, "cancel") if tran_id else "unknown")


@payments_router.post("/sslcommerz/ipn", include_in_schema=False)
async def gateway_ipn(request: Request) -> dict:
    data = await _form(request)
    tran_id = data.get("tran_id", "")
    if not tran_id:
        return {"status": "ignored"}
    gateway_status = data.get("status", "").upper()
    if gateway_status in ("VALID", "VALIDATED"):
        return {"status": _finish(tran_id, data.get("val_id"), "success")}
    if gateway_status in ("FAILED", "CANCELLED", "UNATTEMPTED", "EXPIRED"):
        return {"status": _finish(tran_id, None, "cancel" if gateway_status == "CANCELLED" else "fail")}
    return {"status": "ignored"}


@payments_router.api_route("/shurjopay/return", methods=["GET", "POST"], include_in_schema=False)
async def shurjopay_return(request: Request):
    """shurjoPay sends the customer back here with ?order_id=<its own payment id>."""
    data = {**dict(request.query_params), **(await _form(request) if request.method == "POST" else {})}
    sp_order_id = data.get("order_id", "")
    if not sp_order_id:
        return _back_to_site("", "unknown")

    def verify(payment):
        cfg = shurjopay_config()
        result = shurjopay_verify(cfg, sp_order_id) if cfg else None
        outcome = shurjopay_outcome(result, payment)
        proof = {"val_id": sp_order_id, "bank_tran_id": (result or {}).get("bank_trx_id"),
                 "card_type": (result or {}).get("method")}
        return outcome, proof

    tran_id, status = _settle("val_id", sp_order_id, verify)
    return _back_to_site(tran_id, status)


# ---------------------------------------------------------------------------
# Payment history
# ---------------------------------------------------------------------------

# Payments made before this table existed (or with the simulated gateway)
# live only on the booking / fine rows; they are listed too.
LEGACY_BOOKINGS = """
    SELECT CONCAT('B-', b.id) AS tran_id, 'booking' AS kind, b.id AS ref_id, d.amount,
           d.payment_method AS method, 'paid' AS status, d.paid_at AS created_at, d.paid_at,
           d.transaction_ref AS reference, NULL AS card_type, NULL AS note,
           s.code AS slot_code, a.name AS area_name, b.vehicle_plate,
           /* Member 2 (Humaira)'s part: voucher used on the booking */
           bv.code AS voucher_code, bv.original_amount AS voucher_original,
           bv.discount_amount AS voucher_discount
    FROM bookings b JOIN booking_owners o ON o.booking_id = b.id
    JOIN prebooking_details d ON d.booking_id = b.id
    JOIN slots s ON s.id = b.slot_id JOIN parking_areas a ON a.id = s.area_id
    LEFT JOIN booking_vouchers bv ON bv.booking_id = b.id  /* Member 2's part */
    WHERE o.user_id = %s AND d.payment_status = 'paid'
      AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'booking' AND p.ref_id = b.id
                      AND p.status IN ('paid', 'refund_due'))
"""
LEGACY_FINES = """
    SELECT CONCAT('F-', x.id) AS tran_id, 'fine' AS kind, x.id AS ref_id, x.amount,
           x.payment_method AS method, 'paid' AS status, x.paid_at AS created_at, x.paid_at,
           x.transaction_ref AS reference, NULL AS card_type, NULL AS note,
           s.code AS slot_code, a.name AS area_name, x.vehicle_plate
    FROM violations x JOIN slots s ON s.id = x.slot_id JOIN parking_areas a ON a.id = s.area_id
    WHERE x.user_id = %s AND x.status = 'paid'
      AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.kind = 'fine' AND p.ref_id = x.id
                      AND p.status IN ('paid', 'refund_due'))
"""
PAYMENT_ROWS = """
    SELECT p.tran_id, p.kind, p.ref_id, p.amount, p.method, p.status, p.created_at, p.paid_at,
           COALESCE(p.bank_tran_id, p.tran_id) AS reference, p.card_type, p.note,
           COALESCE(sb.code, sf.code, sw.code) AS slot_code,
           COALESCE(ab.name, af.name, aw.name) AS area_name,
           COALESCE(b.vehicle_plate, x.vehicle_plate, w.vehicle_plate) AS vehicle_plate,
           /* Member 2 (Humaira)'s part: voucher used on the booking */
           bv.code AS voucher_code, bv.original_amount AS voucher_original,
           bv.discount_amount AS voucher_discount
    FROM payments p
    LEFT JOIN bookings b ON p.kind = 'booking' AND b.id = p.ref_id
    LEFT JOIN booking_vouchers bv ON bv.booking_id = b.id  /* Member 2's part */
    LEFT JOIN slots sb ON sb.id = b.slot_id LEFT JOIN parking_areas ab ON ab.id = sb.area_id
    LEFT JOIN violations x ON p.kind = 'fine' AND x.id = p.ref_id
    LEFT JOIN slots sf ON sf.id = x.slot_id LEFT JOIN parking_areas af ON af.id = sf.area_id
    LEFT JOIN parking_sessions w ON p.kind = 'walkin' AND w.id = p.ref_id
    LEFT JOIN slots sw ON sw.id = w.slot_id LEFT JOIN parking_areas aw ON aw.id = sw.area_id
    WHERE p.user_id = %s
"""
KIND_LABEL = {"booking": "Pre-booking", "fine": "Overstay fine", "walkin": "Walk-in parking"}


def _payment_out(r: dict) -> dict:
    return {"tran_id": r["tran_id"], "kind": r["kind"], "for": f"{KIND_LABEL.get(r['kind'], r['kind'])} #{r['ref_id']}",
            "ref_id": r["ref_id"], "amount": float(r["amount"]), "currency": CURRENCY,
            "method": r["method"] or "—", "status": r["status"],
            "date": as_utc(r["paid_at"] or r["created_at"]), "reference": r["reference"],
            "card_type": r["card_type"], "note": r["note"], "slot_code": r["slot_code"],
            "area_name": r["area_name"], "vehicle_plate": r["vehicle_plate"],
            
            # Member 2's part: discount voucher used on a pre-booking (amount is after the discount)
            "voucher": {"code": r["voucher_code"], "original_amount": float(r["voucher_original"]),
                        "discount_amount": float(r["voucher_discount"])} if r.get("voucher_code") else None}


@payments_router.get("/mine")
def my_payments(user: CurrentDriver,
                method: Literal["Cash", "Card", "Online"] | None = Query(None),
                status: Literal["paid", "initiated", "failed", "cancelled", "refund_due"] | None = Query(None),
                date_from: datetime | None = Query(None), date_to: datetime | None = Query(None)) -> dict:
    start = normalize_datetime(date_from) if date_from else None
    end = normalize_datetime(date_to) if date_to else None
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(PAYMENT_ROWS, (user["id"],))
        rows = list(cursor.fetchall())
        cursor.execute(LEGACY_BOOKINGS, (user["id"],))
        rows += list(cursor.fetchall())
        cursor.execute(LEGACY_FINES, (user["id"],))
        rows += list(cursor.fetchall())
        out = []
        for r in rows:
            when = r["paid_at"] or r["created_at"]
            if method and r["method"] != method:
                continue
            if status and r["status"] != status:
                continue
            if (start and when < start) or (end and when >= end):
                continue
            out.append(_payment_out(r))
        out.sort(key=lambda p: p["date"], reverse=True)
        paid = [p for p in out if p["status"] == "paid"]
        summary = {"count": len(out), "paid_count": len(paid),
                   "total_paid": float(sum(money(p["amount"]) for p in paid)),
                   "by_method": {m: float(sum(money(p["amount"]) for p in paid if p["method"] == m))
                                 for m in ("Card", "Online", "Cash")},
                   "currency": CURRENCY}
        return {"payments": out, "summary": summary, "gateway": active_gateway() or "simulated"}
    finally:
        cursor.close()
        db.close()


@payments_router.get("/tran/{tran_id}")
def one_payment(tran_id: str, user: CurrentDriver) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(PAYMENT_ROWS + " AND p.tran_id = %s", (user["id"], tran_id))
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Payment not found.")
        return {"payment": _payment_out(row)}
    finally:
        cursor.close()
        db.close()


# ---------------------------------------------------------------------------
# Attendant: walk-in payment at entry and cash at the exit gate
# ---------------------------------------------------------------------------


def walkin_fee_for_window(cursor, vehicle_plate: str, slot_type: str, slot_rate,
                          start_at: datetime, end_at: datetime) -> Decimal:
    """Estimate a walk-in fee for a chosen duration or calculate its final fee at exit."""
    cursor.execute("SELECT vehicle_type FROM vehicles WHERE plate_key = %s LIMIT 1",
                   (plate_key(vehicle_plate),))
    vehicle = cursor.fetchone()
    vehicle_type = vehicle["vehicle_type"] if vehicle else slot_type
    rate = (lookup_rate(cursor, vehicle_type, slot_type)
            or (Decimal(slot_rate) if slot_rate is not None else None)
            or Decimal(DEFAULT_RATES.get(slot_type, 50)))
    return money(money(rate) * billed_hours(start_at, end_at))


def _walkin_fee(cursor, session: dict) -> Decimal:
    """Final walk-in fee based on actual time parked."""
    return walkin_fee_for_window(cursor, session["vehicle_plate"], session["slot_type"],
                                 session["slot_rate"], session["entry_at"], session["exit_at"])


def _dues(cursor, host_id: int, session_id: int | None = None) -> list[dict]:
    sql = f"""
        SELECT p.id, p.booking_id, p.vehicle_plate, p.entry_at, p.exit_at, {SESSION_PLATE_KEY} AS pkey,
               s.code AS slot_code, s.slot_type, s.hourly_rate AS slot_rate, {SESSION_DRIVER} AS driver_id,
               x.id AS fine_id, x.amount AS fine_amount, x.status AS fine_status,
               (SELECT COALESCE(SUM(q.amount),0) FROM payments q WHERE q.kind = 'walkin' AND q.ref_id = p.id
                  AND q.status = 'paid') AS walkin_paid_amount
        FROM parking_sessions p JOIN slots s ON s.id = p.slot_id
        LEFT JOIN violations x ON x.session_id = p.id
        WHERE s.host_id = %s AND p.exit_at IS NOT NULL"""
    params: list = [host_id]
    if session_id is None:
        sql += " AND p.exit_at >= %s"
        params.append(utcnow() - DUES_WINDOW)
    else:
        sql += " AND p.id = %s"
        params.append(session_id)
    cursor.execute(sql + " ORDER BY p.exit_at DESC", tuple(params))
    out = []
    for r in list(cursor.fetchall()):
        walkin = (Decimal("0") if r["booking_id"] else
                  max(Decimal("0"), _walkin_fee(cursor, r) - money(r["walkin_paid_amount"])))
        fine = money(r["fine_amount"]) if r["fine_status"] == "pending" else Decimal("0")
        if walkin + fine <= 0:
            continue
        out.append({"session_id": r["id"], "vehicle_plate": r["vehicle_plate"], "slot_code": r["slot_code"],
                    "entry_at": as_utc(r["entry_at"]), "exit_at": as_utc(r["exit_at"]),
                    "walk_in": r["booking_id"] is None, "walkin_fee": float(walkin),
                    "fine_id": r["fine_id"] if fine > 0 else None, "fine": float(fine),
                    "total": float(walkin + fine), "currency": CURRENCY, "driver_id": r["driver_id"]})
    return out


@payments_router.get("/attendant/dues")
def cash_dues(att: CurrentAttendant) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        sync_fines(cursor)  # a vehicle that just left late gets its fine right away
        db.commit()
        return {"dues": _dues(cursor, att["host_id"])}
    finally:
        cursor.close()
        db.close()


@payments_router.post("/attendant/cash/{session_id}")
def record_cash(session_id: int, att: CurrentAttendant) -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        sync_fines(cursor)
        dues = _dues(cursor, att["host_id"], session_id)
        if not dues:
            raise HTTPException(status_code=404, detail="Nothing is owed for this vehicle.")
        due = dues[0]
        received = []
        if due["walkin_fee"] > 0:
            record_payment(cursor, tran_id=new_tran_id("walkin", session_id), user_id=due["driver_id"],
                           kind="walkin", ref_id=session_id, amount=money(due["walkin_fee"]),
                           method="Cash", gateway="cash", status="paid", recorded_by=att["id"])
            received.append("walk-in fee")
        if due["fine_id"]:
            tran_id = new_tran_id("fine", due["fine_id"])
            cursor.execute("""UPDATE violations SET status = 'paid', payment_method = 'Cash', transaction_ref = %s,
                              paid_at = %s WHERE id = %s AND status = 'pending'""",
                           (tran_id, utcnow(), due["fine_id"]))
            if cursor.rowcount:
                record_payment(cursor, tran_id=tran_id, user_id=due["driver_id"], kind="fine",
                               ref_id=due["fine_id"], amount=money(due["fine"]), method="Cash",
                               gateway="cash", status="paid", recorded_by=att["id"])
                received.append("fine")
        db.commit()
        return {"received": due["total"], "currency": CURRENCY, "items": received,
                "vehicle_plate": due["vehicle_plate"]}
    except Exception:
        db.rollback()
        raise
    finally:
        cursor.close()
        db.close()

"""Pydantic schemas for the Booking Modification & Cancellation module."""
from datetime import datetime

from pydantic import BaseModel

from app.schemas.history import SlotInfo


class BookingItem(BaseModel):
    id: int
    vehicle_id: int
    plate_number: str
    vehicle_type: str
    slot: SlotInfo
    start_time: datetime
    end_time: datetime
    duration_hours: float
    hourly_rate: float
    estimated_fee: float
    discount_amount: float
    total_amount: float
    status: str  # Pending / Confirmed / Cancelled
    created_at: datetime | None = None
    cancelled_at: datetime | None = None

    amount_paid: float  # pre-paid amount actually received
    payment_status: str | None = None
    refund_amount: float

    # What the driver may do right now
    can_modify: bool
    can_cancel: bool
    locked_reason: str | None = None  # why modify/cancel are disabled
    refund_eligible: bool  # would a cancellation right now be refunded?
    refund_deadline: datetime | None = None  # end of the refund period
    refund_if_cancelled: float  # money back if cancelled right now
    can_pay: bool = False  # Pending booking whose pre-payment is still due


class ChangeRequest(BaseModel):
    start_time: datetime
    end_time: datetime


class ChangePreview(BaseModel):
    valid: bool
    message: str | None = None  # why it is not valid (past time, conflict, ...)
    conflict: bool = False
    changed: bool = False
    hours: float | None = None
    estimated_fee: float | None = None
    discount_amount: float | None = None
    total_amount: float | None = None
    amount_paid: float = 0
    difference: float | None = None  # new total - already paid (+ = more to pay, - = credit)


class CancelPreview(BaseModel):
    booking_id: int
    refund_eligible: bool
    refund_amount: float
    amount_paid: float
    refund_deadline: datetime | None = None
    message: str


class CancelResult(BaseModel):
    booking: BookingItem
    refund_amount: float
    message: str


class BookingList(BaseModel):
    scope: str
    total: int
    items: list[BookingItem]
    refund_period_minutes: int

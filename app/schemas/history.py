"""Pydantic schemas for the Vehicle Parking History module."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class SlotInfo(BaseModel):
    slot_code: str
    area: str
    floor: str
    building_name: str | None = None
    road_no: str | None = None


class BookingEvent(BaseModel):
    booking_id: int
    slot: SlotInfo
    start_time: datetime
    end_time: datetime
    booked_hours: float
    hourly_rate: float
    estimated_fee: float
    discount_amount: float
    total_amount: float
    refund_amount: float
    booking_status: str  # Pending / Confirmed / Cancelled
    payment_status: str | None = None  # status of the pre-payment, if any
    # From the real entry/exit session (None if the car never entered)
    entry_time: datetime | None = None
    exit_time: datetime | None = None
    actual_minutes: int | None = None
    session_status: str | None = None  # Active / Completed
    is_overstay: bool = False


class FineEvent(BaseModel):
    violation_id: int
    booking_id: int | None = None
    slot: SlotInfo | None = None
    overstay_minutes: int
    fine_amount: float
    fine_status: str  # Pending / Paid / Waived
    waive_reason: str | None = None


class PaymentEvent(BaseModel):
    payment_id: int
    purpose: Literal["booking", "fine"]
    related_id: int  # booking id or violation id
    slot_code: str | None = None
    amount: float
    method: str
    payment_status: str  # Pending / Paid / Failed / Refunded
    transaction_id: str | None = None


class TimelineItem(BaseModel):
    kind: Literal["booking", "fine", "payment"]
    occurred_at: datetime
    status: str
    amount: float
    booking: BookingEvent | None = None
    fine: FineEvent | None = None
    payment: PaymentEvent | None = None


class MonthlySpend(BaseModel):
    month: str  # YYYY-MM
    bookings: float
    fines: float
    refunds: float
    net: float


class HistorySummary(BaseModel):
    bookings_total: int
    bookings_cancelled: int
    total_parked_minutes: int
    fines_total: int
    fines_pending_amount: float
    fines_paid_amount: float
    fines_waived_amount: float
    paid_for_bookings: float
    paid_for_fines: float
    refunded: float
    total_paid: float
    net_spent: float
    monthly: list[MonthlySpend]


class VehicleInfo(BaseModel):
    id: int
    plate_number: str
    vehicle_type: str


class VehicleCard(VehicleInfo):
    bookings_total: int
    net_spent: float
    pending_fines_amount: float
    last_parked_at: datetime | None = None


class VehicleHistory(BaseModel):
    vehicle: VehicleInfo
    date_from: str | None = None
    date_to: str | None = None
    summary: HistorySummary
    total: int
    limit: int
    offset: int
    items: list[TimelineItem]

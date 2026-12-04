from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.migration_db import Base
from backend.app.models.enums import SessionStatus


class ParkingSession(Base):
    """One entry-to-exit stay of a vehicle. Created at entry, closed at exit."""

    __tablename__ = "parking_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), index=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"), index=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id"), index=True)

    entry_time: Mapped[datetime] = mapped_column(DateTime)
    exit_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    entry_gate_id: Mapped[int] = mapped_column(ForeignKey("gates.id"))
    exit_gate_id: Mapped[int | None] = mapped_column(ForeignKey("gates.id"), nullable=True)
    status: Mapped[SessionStatus] = mapped_column(
        Enum(SessionStatus, native_enum=False, length=20), default=SessionStatus.active
    )

    # Plate Recognizer API images (file paths/URLs) and the plate the API read
    entry_plate_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    exit_plate_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Set by the scheduled overstay-detection job
    is_overstay: Mapped[bool] = mapped_column(Boolean, default=False)

    booking = relationship("Booking")
    vehicle = relationship("Vehicle")
    slot = relationship("Slot")
    entry_gate = relationship("Gate", foreign_keys=[entry_gate_id])
    exit_gate = relationship("Gate", foreign_keys=[exit_gate_id])

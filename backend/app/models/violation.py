from datetime import datetime, timezone

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.migration_db import Base
from backend.app.models.enums import ViolationStatus


def _now():
    return datetime.now(timezone.utc)


class Violation(Base):
    """Overstay fine. At most one per parking session."""

    __tablename__ = "violations"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("parking_sessions.id"), unique=True
    )
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"), index=True)
    overstay_minutes: Mapped[int] = mapped_column(Integer)
    fine_amount: Mapped[float] = mapped_column(Float)
    status: Mapped[ViolationStatus] = mapped_column(
        Enum(ViolationStatus, native_enum=False, length=20),
        default=ViolationStatus.pending,
    )
    waive_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    waived_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    session = relationship("ParkingSession")
    vehicle = relationship("Vehicle")

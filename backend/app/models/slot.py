from datetime import datetime, timezone

from sqlalchemy import DateTime, Enum, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.migration_db import Base
from backend.app.models.enums import SlotStatus, SlotType


def _now():
    return datetime.now(timezone.utc)


class Slot(Base):
    """A parking slot. Fields follow the Host Panel > Parking Slots design."""

    __tablename__ = "slots"

    id: Mapped[int] = mapped_column(primary_key=True)
    slot_code: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # e.g. D-101
    area: Mapped[str] = mapped_column(String(100), index=True)  # e.g. Dhanmondi
    floor: Mapped[str] = mapped_column(String(10))  # e.g. B2, 1, 2
    road_no: Mapped[str | None] = mapped_column(String(30), nullable=True)
    building_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    slot_type: Mapped[SlotType] = mapped_column(
        Enum(SlotType, native_enum=False, length=20), default=SlotType.standard
    )
    # Maintenance slots are excluded from booking and availability counts
    status: Mapped[SlotStatus] = mapped_column(
        Enum(SlotStatus, native_enum=False, length=20), default=SlotStatus.active
    )
    # Filled from the map pin / Nominatim geocoding
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

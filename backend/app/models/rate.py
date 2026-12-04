from sqlalchemy import Enum, Float, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.migration_db import Base
from backend.app.models.enums import SlotType, VehicleType


class Rate(Base):
    """Hourly parking rate for a (vehicle type, slot type) pair. Set by the host."""

    __tablename__ = "rates"
    __table_args__ = (UniqueConstraint("vehicle_type", "slot_type"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    vehicle_type: Mapped[VehicleType] = mapped_column(
        Enum(VehicleType, native_enum=False, length=20)
    )
    slot_type: Mapped[SlotType] = mapped_column(
        Enum(SlotType, native_enum=False, length=20)
    )
    hourly_rate: Mapped[float] = mapped_column(Float)


class SystemSetting(Base):
    """Simple key/value settings, e.g. overstay_fine_rate, refund_period_minutes."""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(String(100))

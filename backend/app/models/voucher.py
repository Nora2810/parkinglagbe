from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, Float, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.migration_db import Base
from backend.app.models.enums import DiscountType, VehicleType


class Voucher(Base):
    __tablename__ = "vouchers"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    discount_type: Mapped[DiscountType] = mapped_column(
        Enum(DiscountType, native_enum=False, length=20)
    )
    discount_value: Mapped[float] = mapped_column(Float)  # percent (0-100) or taka
    valid_from: Mapped[datetime] = mapped_column(DateTime)
    valid_to: Mapped[datetime] = mapped_column(DateTime)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # NULL = applies to every vehicle type
    vehicle_type: Mapped[VehicleType | None] = mapped_column(
        Enum(VehicleType, native_enum=False, length=20), nullable=True
    )

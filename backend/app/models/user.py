from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.migration_db import Base
from backend.app.models.enums import Role


def _now():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(150), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(
        Enum(Role, native_enum=False, length=20), default=Role.driver
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Only attendants are linked to a gate
    gate_id: Mapped[int | None] = mapped_column(ForeignKey("gates.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    gate = relationship("Gate", back_populates="attendants")
    vehicles = relationship(
        "Vehicle", back_populates="owner", cascade="all, delete-orphan"
    )

# Import every model here so Base.metadata knows about all tables.
from app.models.booking import Booking  # noqa: F401
from app.models.enums import (  # noqa: F401
    BookingStatus,
    DiscountType,
    PaymentMethod,
    PaymentStatus,
    Role,
    SessionStatus,
    SlotStatus,
    SlotType,
    VehicleType,
    ViolationStatus,
)
from app.models.gate import Gate  # noqa: F401
from app.models.parking_session import ParkingSession  # noqa: F401
from app.models.payment import Invoice, Payment  # noqa: F401
from app.models.rate import Rate, SystemSetting  # noqa: F401
from app.models.slot import Slot  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.vehicle import Vehicle  # noqa: F401
from app.models.violation import Violation  # noqa: F401
from app.models.voucher import Voucher  # noqa: F401

# Import every model here so Base.metadata knows about all tables.
from backend.app.models.booking import Booking  # noqa: F401
from backend.app.models.enums import (  # noqa: F401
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
from backend.app.models.gate import Gate  # noqa: F401
from backend.app.models.parking_session import ParkingSession  # noqa: F401
from backend.app.models.payment import Invoice, Payment  # noqa: F401
from backend.app.models.rate import Rate, SystemSetting  # noqa: F401
from backend.app.models.slot import Slot  # noqa: F401
from backend.app.models.user import User  # noqa: F401
from backend.app.models.vehicle import Vehicle  # noqa: F401
from backend.app.models.violation import Violation  # noqa: F401
from backend.app.models.voucher import Voucher  # noqa: F401

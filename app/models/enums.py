import enum


class Role(str, enum.Enum):
    driver = "driver"
    attendant = "attendant"
    host = "host"


class VehicleType(str, enum.Enum):
    car = "Car"
    bike = "Bike"
    electric = "Electric"
    handicap = "Handicap"


class SlotType(str, enum.Enum):
    standard = "Standard"  # legacy: accepts Car and Bike (kept so the rates table still works)
    car = "Car"
    bike = "Bike"
    electric = "Electric"
    handicap = "Handicap"


class SlotStatus(str, enum.Enum):
    active = "Active"
    maintenance = "Maintenance"


class BookingStatus(str, enum.Enum):
    pending = "Pending"  # created, waiting for payment verification
    confirmed = "Confirmed"  # pre-payment verified
    cancelled = "Cancelled"


class SessionStatus(str, enum.Enum):
    active = "Active"  # vehicle is inside
    completed = "Completed"  # vehicle has exited


class ViolationStatus(str, enum.Enum):
    pending = "Pending"
    paid = "Paid"
    waived = "Waived"


class DiscountType(str, enum.Enum):
    percent = "Percent"
    fixed = "Fixed"


class PaymentMethod(str, enum.Enum):
    cash = "Cash"
    card = "Card"
    online = "Online"  # includes bKash via SSLCommerz


class PaymentStatus(str, enum.Enum):
    pending = "Pending"
    paid = "Paid"
    failed = "Failed"
    refunded = "Refunded"

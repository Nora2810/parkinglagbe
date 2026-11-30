from fastapi import APIRouter

router = APIRouter(prefix="/api/bookings", tags=["Bookings"])


@router.get("/ping")
def ping():
    return {"module": "bookings", "status": "stub"}

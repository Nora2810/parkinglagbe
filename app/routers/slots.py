from fastapi import APIRouter

router = APIRouter(prefix="/api/slots", tags=["Slots & Availability"])


@router.get("/ping")
def ping():
    return {"module": "slots", "status": "stub"}

from fastapi import APIRouter

router = APIRouter(prefix="/api/payments", tags=["Payments & Billing"])


@router.get("/ping")
def ping():
    return {"module": "payments", "status": "stub"}

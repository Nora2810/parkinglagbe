from fastapi import APIRouter

router = APIRouter(prefix="/api/analytics", tags=["Host Analytics"])


@router.get("/ping")
def ping():
    return {"module": "analytics", "status": "stub"}

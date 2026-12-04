from fastapi import APIRouter

router = APIRouter(prefix="/api/auth", tags=["Auth & Host Access"])


@router.get("/ping")
def ping():
    return {"module": "auth", "status": "stub"}

from fastapi import APIRouter

router = APIRouter(prefix="/api/vehicles", tags=["Vehicles"])


@router.get("/ping")
def ping():
    return {"module": "vehicles", "status": "stub"}

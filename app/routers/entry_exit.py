from fastapi import APIRouter

router = APIRouter(prefix="/api/entry-exit", tags=["Entry-Exit & Violations"])


@router.get("/ping")
def ping():
    return {"module": "entry_exit", "status": "stub"}

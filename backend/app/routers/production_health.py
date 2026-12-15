from fastapi import APIRouter, HTTPException
from app.services.production_checks import readiness_checks, is_ready

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/live")
def live():
    return {"status":"alive"}


@router.get("/ready")
def ready():
    checks = readiness_checks()
    if not is_ready():
        raise HTTPException(status_code=503, detail={"status":"not_ready","checks":checks})
    return {"status":"ready","checks":checks}

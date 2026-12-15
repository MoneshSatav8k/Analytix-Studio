from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from app.auth.dependencies import get_current_user
from app.services.tenant_resolver import TenantContext
from app.services.advanced_analytics import moving_average, zscore_anomalies, linear_forecast

router = APIRouter(prefix="/advanced-analytics", tags=["advanced-analytics"])


class SeriesIn(BaseModel):
    values: list[float] = Field(max_length=5000)
    window: int = 3
    anomaly_threshold: float = 3.0
    forecast_periods: int = 3


@router.post("/series")
def analyze(body: SeriesIn, ctx: TenantContext = Depends(get_current_user)):
    return {
        "moving_average": moving_average(body.values, body.window),
        "anomalies": zscore_anomalies(body.values, body.anomaly_threshold),
        "forecast": linear_forecast(body.values, max(1, min(body.forecast_periods, 24))),
    }

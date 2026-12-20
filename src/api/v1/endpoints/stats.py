import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.exc import SQLAlchemyError

from src.api.dependencies import get_stats_service
from src.schemas.stats import StatsResponse
from src.services.stats_service import InvalidStatsRangeError, StatsService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stats", tags=["Stats"])


@router.get("", response_model=StatsResponse)
async def get_stats_endpoint(
    raw_request: Request,
    from_dt: datetime | None = Query(
        default=None,
        description="Нижняя граница интервала (ISO 8601, включительно). Наивное время трактуется как UTC.",
    ),
    to_dt: datetime | None = Query(
        default=None,
        description="Верхняя граница интервала (ISO 8601, включительно). Наивное время трактуется как UTC.",
    ),
    stats_service: StatsService = Depends(get_stats_service),
) -> StatsResponse:
    try:
        return await stats_service.get_stats(from_dt=from_dt, to_dt=to_dt)
    except InvalidStatsRangeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (SQLAlchemyError, OSError) as exc:
        logger.warning(
            "Failed to query masking statistics",
            extra={
                "request_id": getattr(raw_request.state, "request_id", None),
                "error_type": type(exc).__name__,
            },
        )
        raise HTTPException(
            status_code=503,
            detail="Statistics storage is temporarily unavailable",
        ) from exc

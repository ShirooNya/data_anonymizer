import logging
from datetime import datetime, timezone

from src.repositories.stats_repository import MaskingEventCreate, StatsRepository
from src.schemas.stats import StatsResponse

logger = logging.getLogger(__name__)


class InvalidStatsRangeError(ValueError):
    """Поднимается, когда from_dt позже to_dt."""


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class StatsService:
    def __init__(self, repository: StatsRepository):
        self._repository = repository

    async def record_event_safe(self, event: MaskingEventCreate) -> None:
        # Fail-open: сбой записи статистики не должен влиять на успешный ответ /mask/*
        try:
            await self._repository.record_event(event)
        except Exception as exc:
            logger.warning(
                "Failed to persist masking audit event",
                extra={
                    "request_id": event.request_id,
                    "operation_type": event.operation_type,
                    "cache_status": event.cache_status,
                    "error_type": type(exc).__name__,
                },
            )

    async def get_stats(
        self,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
    ) -> StatsResponse:
        normalized_from = _ensure_utc(from_dt)
        normalized_to = _ensure_utc(to_dt)
        if (
            normalized_from is not None
            and normalized_to is not None
            and normalized_from > normalized_to
        ):
            raise InvalidStatsRangeError("from_dt must be less than or equal to to_dt")
        return await self._repository.get_stats(
            from_dt=normalized_from,
            to_dt=normalized_to,
        )

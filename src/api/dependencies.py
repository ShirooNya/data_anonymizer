from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.cache.mask_cache import MaskResponseCache
from src.core.config import settings
from src.db.session import async_session_factory, get_db
from src.repositories.stats_repository import PostgresStatsRepository, StatsRepository
from src.services.mask_service import MaskService
from src.services.rule_service import RuleService
from src.services.stats_service import StatsService


def get_rule_service(db: AsyncSession = Depends(get_db)) -> RuleService:
    return RuleService(db)


def get_mask_cache(request: Request) -> MaskResponseCache:
    cache = getattr(request.app.state, "mask_cache", None)
    if cache is not None:
        return cache
    # Защитный fail-open на случай вызова приложения без lifespan (например, в тестах)
    return MaskResponseCache(
        client=None,
        ttl_seconds=settings.mask_cache_ttl_seconds,
        enabled=settings.mask_cache_enabled,
    )


def get_mask_service(
    rule_service: RuleService = Depends(get_rule_service),
    mask_cache: MaskResponseCache = Depends(get_mask_cache),
) -> MaskService:
    return MaskService(rule_service, response_cache=mask_cache)


def get_stats_repository() -> StatsRepository:
    return PostgresStatsRepository(async_session_factory)


def get_stats_service(
    repository: StatsRepository = Depends(get_stats_repository),
) -> StatsService:
    return StatsService(repository)

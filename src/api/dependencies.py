from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.cache.mask_cache import MaskResponseCache
from src.core.config import settings
from src.db.session import async_session_factory, get_db
from src.repositories.stats_repository import PostgresStatsRepository, StatsRepository
from src.repositories.task_repository import PostgresTaskRepository, TaskRepository
from src.queue.rabbitmq import RabbitMQPublisher, TaskQueuePublisher
from src.services.mask_service import MaskService
from src.services.rule_service import RuleService
from src.services.stats_service import StatsService
from src.services.task_service import TaskService
from src.storage.file_storage import FileStorage, LocalFileStorage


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


def get_task_repository() -> TaskRepository:
    return PostgresTaskRepository(async_session_factory)


def get_file_storage() -> FileStorage:
    return LocalFileStorage(settings.task_storage_dir)


def get_task_publisher(request: Request) -> TaskQueuePublisher:
    publisher = getattr(request.app.state, "task_publisher", None)
    if publisher is not None:
        return publisher
    return RabbitMQPublisher(settings)


def get_task_service(
    repository: TaskRepository = Depends(get_task_repository),
    storage: FileStorage = Depends(get_file_storage),
    publisher: TaskQueuePublisher = Depends(get_task_publisher),
) -> TaskService:
    return TaskService(
        repository=repository,
        storage=storage,
        publisher=publisher,
        cfg=settings,
    )

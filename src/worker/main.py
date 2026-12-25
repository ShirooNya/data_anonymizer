import asyncio
import csv
import logging
import signal
import time

from sqlalchemy import select

from src.core.config import Settings, settings
from src.core.logging import setup_logging
from src.db.models.rule import MaskingRule
from src.db.models.task import TaskStatus
from src.db.session import async_session_factory, engine
from src.engine.loader import RuleCache, rule_cache
from src.queue.rabbitmq import TaskMessage, declare_topology
from src.repositories.task_repository import PostgresTaskRepository, TaskRepository
from src.services.file_masker import LineTooLongError, mask_file_streaming
from src.storage.file_storage import FileStorage, LocalFileStorage

logger = logging.getLogger(__name__)

_PERMANENT_ERROR_CODES: tuple[tuple[type[BaseException], str], ...] = (
    (UnicodeDecodeError, "INVALID_ENCODING"),
    (FileNotFoundError, "INPUT_FILE_MISSING"),
    (csv.Error, "INVALID_CSV"),
    (LineTooLongError, "LINE_TOO_LONG"),
    (ValueError, "INVALID_FILE_FORMAT"),
)


def _classify_permanent_error(exc: BaseException) -> str | None:
    for exc_type, code in _PERMANENT_ERROR_CODES:
        if isinstance(exc, exc_type):
            return code
    return None


class TaskWorker:
    def __init__(
        self,
        *,
        repository: TaskRepository,
        storage: FileStorage,
        rules_loader,
        cache: RuleCache = rule_cache,
        cfg: Settings = settings,
    ):
        self._repository = repository
        self._storage = storage
        self._rules_loader = rules_loader
        self._cache = cache
        self._cfg = cfg

    async def process_message(self, message: TaskMessage) -> None:
        task_id = message.task_id
        started = time.perf_counter()

        claimed = await self._repository.claim_for_processing(task_id)
        if not claimed:
            existing = await self._repository.get(task_id)
            if existing is None:
                logger.warning(
                    "Task record not found for queue message; skipping",
                    extra={"task_id": str(task_id), "request_id": message.request_id},
                )
                return
            logger.info(
                "Skipping task already claimed or finalized",
                extra={
                    "task_id": str(task_id),
                    "request_id": message.request_id,
                    "task_status": existing.status.value,
                },
            )
            return

        task = await self._repository.get(task_id)
        if task is None:
            logger.warning(
                "Claimed task disappeared before processing",
                extra={"task_id": str(task_id), "request_id": message.request_id},
            )
            return

        input_path = self._storage.input_path(task_id)
        output_tmp = self._storage.output_tmp_path(task_id)
        if not self._storage.has_input(task_id):
            await self._repository.mark_failed(task_id, "INPUT_FILE_MISSING")
            logger.warning(
                "Input file missing for masking task",
                extra={
                    "task_id": str(task_id),
                    "request_id": message.request_id,
                    "error_code": "INPUT_FILE_MISSING",
                },
            )
            return

        try:
            snapshot = await self._cache.get_rules(self._rules_loader)

            async def _on_progress(percent: int) -> None:
                await self._repository.update_progress(task_id, percent)

            total_entities = await mask_file_streaming(
                input_path,
                output_tmp,
                file_ext=task.file_ext,
                rules=snapshot.rules,
                chunk_chars=self._cfg.task_chunk_chars,
                max_line_chars=self._cfg.task_max_line_chars,
                progress_step=self._cfg.task_progress_step,
                on_progress=_on_progress,
            )
            self._storage.commit_output_tmp(task_id)
            await self._repository.mark_completed(task_id, total_entities=total_entities)

            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            logger.info(
                "Masking task completed",
                extra={
                    "task_id": str(task_id),
                    "request_id": message.request_id,
                    "task_status": TaskStatus.COMPLETED.value,
                    "file_ext": task.file_ext,
                    "file_size_bytes": task.file_size_bytes,
                    "total_entities": total_entities,
                    "rules_version": snapshot.version,
                    "source": snapshot.source,
                    "duration_ms": duration_ms,
                },
            )
        except Exception as exc:
            self._storage.remove_output_tmp(task_id)
            error_code = _classify_permanent_error(exc)
            if error_code is not None:
                await self._repository.mark_failed(task_id, error_code)
                logger.warning(
                    "Masking task failed with permanent file error",
                    extra={
                        "task_id": str(task_id),
                        "request_id": message.request_id,
                        "task_status": TaskStatus.FAILED.value,
                        "error_code": error_code,
                        "error_type": type(exc).__name__,
                    },
                )
                return

            await self._repository.mark_failed(task_id, "INTERNAL_ERROR")
            logger.error(
                "Masking task failed with unexpected error",
                extra={
                    "task_id": str(task_id),
                    "request_id": message.request_id,
                    "task_status": TaskStatus.FAILED.value,
                    "error_code": "INTERNAL_ERROR",
                    "error_type": type(exc).__name__,
                },
            )
            raise


async def _load_active_rules_from_db():
    async with async_session_factory() as session:
        stmt = (
            select(MaskingRule)
            .where(MaskingRule.is_active.is_(True))
            .order_by(MaskingRule.priority.desc(), MaskingRule.name.asc())
        )
        return list((await session.execute(stmt)).scalars().all())


async def run_worker() -> None:
    import aio_pika

    setup_logging(settings.log_level)
    logger.info(
        "Starting Data Anonymizer Worker",
        extra={"queue_name": settings.rabbitmq_queue},
    )

    repository = PostgresTaskRepository(async_session_factory)
    storage = LocalFileStorage(settings.task_storage_dir)
    worker = TaskWorker(
        repository=repository,
        storage=storage,
        rules_loader=_load_active_rules_from_db,
        cache=rule_cache,
        cfg=settings,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    connection = None
    while not stop_event.is_set():
        try:
            connection = await aio_pika.connect_robust(
                settings.rabbitmq_url,
                timeout=settings.rabbitmq_connect_timeout,
            )
            break
        except Exception as exc:
            logger.warning(
                "RabbitMQ unavailable on worker startup; retrying in 2s",
                extra={"error_type": type(exc).__name__, "queue_name": settings.rabbitmq_queue},
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=2.0)
            except TimeoutError:
                pass

    if connection is None:
        await engine.dispose()
        logger.info("Stopped Data Anonymizer Worker before broker connection")
        return

    try:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=settings.rabbitmq_prefetch_count)
        _, queue = await declare_topology(channel, settings)

        async def _handle(raw_message) -> None:
            # Ошибки без перехвата уходят в DLQ через reject(requeue=False)
            async with raw_message.process(requeue=False):
                task_message = TaskMessage.from_bytes(raw_message.body)
                await worker.process_message(task_message)

        await queue.consume(_handle)
        await stop_event.wait()
    finally:
        await connection.close()
        await engine.dispose()
        logger.info("Stopped Data Anonymizer Worker")


if __name__ == "__main__":
    asyncio.run(run_worker())

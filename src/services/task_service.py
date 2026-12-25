import logging
from pathlib import Path
import uuid

from src.core.config import Settings, settings
from src.db.models.task import TaskStatus
from src.queue.rabbitmq import TaskMessage, TaskQueuePublisher
from src.repositories.task_repository import TaskRecord, TaskRepository
from src.schemas.task import TaskStatusResponse, TaskUploadResponse
from src.storage.file_storage import AsyncChunkReader, FileStorage

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = frozenset({".txt", ".csv"})
MEDIA_TYPES_BY_EXT = {
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
}


class UnsupportedFileTypeError(Exception):
    """Загружен файл с неподдерживаемым расширением."""


class TaskNotFoundError(Exception):
    """Задача не найдена."""


class TaskNotReadyError(Exception):
    """Файл ещё не готов к скачиванию или задача завершилась с ошибкой."""


class TaskResultMissingError(Exception):
    """Задача завершена, но файл результата отсутствует в хранилище."""


class TaskQueueUnavailableError(Exception):
    """Не удалось поставить задачу в очередь RabbitMQ."""


class TaskDatabaseUnavailableError(Exception):
    """Не удалось сохранить или прочитать задачу в PostgreSQL."""


def validate_file_extension(filename: str | None) -> str:
    if not filename:
        raise UnsupportedFileTypeError("Filename is required")
    # Берём только расширение без использования клиентского имени файла на диске или в логах
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UnsupportedFileTypeError("Only .txt and .csv files are supported")
    return ext


class TaskService:
    def __init__(
        self,
        *,
        repository: TaskRepository,
        storage: FileStorage,
        publisher: TaskQueuePublisher,
        cfg: Settings = settings,
    ):
        self._repository = repository
        self._storage = storage
        self._publisher = publisher
        self._cfg = cfg

    async def create_task_from_upload(
        self,
        *,
        filename: str | None,
        reader: AsyncChunkReader,
        request_id: str | None = None,
    ) -> TaskUploadResponse:
        file_ext = validate_file_extension(filename)
        task_id = uuid.uuid4()

        file_size = await self._storage.save_upload(
            task_id,
            reader,
            max_bytes=self._cfg.task_max_upload_bytes,
        )

        try:
            record = await self._repository.create(
                task_id=task_id,
                file_ext=file_ext,
                file_size_bytes=file_size,
            )
        except Exception as exc:
            self._storage.cleanup_task(task_id)
            logger.error(
                "Failed to persist masking task in database",
                extra={
                    "task_id": str(task_id),
                    "request_id": request_id,
                    "error_type": type(exc).__name__,
                },
            )
            raise TaskDatabaseUnavailableError("Database is unavailable") from exc

        try:
            await self._publisher.publish(TaskMessage(task_id=task_id, request_id=request_id))
        except Exception as exc:
            # Компенсирующий перевод PENDING -> FAILED при недоступности брокера
            try:
                await self._repository.mark_failed_from_pending(task_id, "QUEUE_UNAVAILABLE")
            except Exception:
                logger.warning(
                    "Failed to mark task FAILED after queue publish error",
                    extra={"task_id": str(task_id), "request_id": request_id},
                )
            self._storage.cleanup_task(task_id)
            logger.error(
                "Failed to publish masking task to queue",
                extra={
                    "task_id": str(task_id),
                    "request_id": request_id,
                    "error_code": "QUEUE_UNAVAILABLE",
                    "error_type": type(exc).__name__,
                },
            )
            raise TaskQueueUnavailableError("Task queue is unavailable") from exc

        logger.info(
            "Accepted file masking task",
            extra={
                "task_id": str(task_id),
                "request_id": request_id,
                "task_status": TaskStatus.PENDING.value,
                "file_ext": file_ext,
                "file_size_bytes": file_size,
            },
        )
        return TaskUploadResponse(
            task_id=record.id,
            status=record.status,
            file_ext=record.file_ext,
            file_size_bytes=record.file_size_bytes,
            created_at=record.created_at,
        )

    async def get_task_status(self, task_id: uuid.UUID) -> TaskStatusResponse:
        try:
            record = await self._repository.get(task_id)
        except Exception as exc:
            logger.error(
                "Failed to fetch task status from database",
                extra={"task_id": str(task_id), "error_type": type(exc).__name__},
            )
            raise TaskDatabaseUnavailableError("Database is unavailable") from exc

        if record is None:
            raise TaskNotFoundError("Task not found")
        return record.to_status_response()

    async def get_download_target(self, task_id: uuid.UUID) -> tuple[TaskRecord, Path, str]:
        try:
            record = await self._repository.get(task_id)
        except Exception as exc:
            logger.error(
                "Failed to fetch task metadata for download",
                extra={"task_id": str(task_id), "error_type": type(exc).__name__},
            )
            raise TaskDatabaseUnavailableError("Database is unavailable") from exc

        if record is None:
            raise TaskNotFoundError("Task not found")
        if record.status != TaskStatus.COMPLETED:
            raise TaskNotReadyError(f"Task is not completed (status={record.status.value})")
        if not self._storage.has_output(task_id):
            raise TaskResultMissingError("Masked output file is missing")

        media_type = MEDIA_TYPES_BY_EXT.get(record.file_ext, "application/octet-stream")
        return record, self._storage.output_path(task_id), media_type

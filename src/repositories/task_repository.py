from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.db.models.task import Task, TaskStatus
from src.schemas.task import TaskStatusResponse


@dataclass(frozen=True)
class TaskRecord:
    id: uuid.UUID
    status: TaskStatus
    progress: int
    file_ext: str
    file_size_bytes: int
    total_entities: int
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime

    def to_status_response(self) -> TaskStatusResponse:
        lead_time_ms: float | None = None
        if self.completed_at is not None:
            delta = (self.completed_at - self.created_at).total_seconds() * 1000.0
            lead_time_ms = round(max(delta, 0.0), 3)
        return TaskStatusResponse(
            task_id=self.id,
            status=self.status,
            progress=self.progress,
            file_ext=self.file_ext,
            file_size_bytes=self.file_size_bytes,
            total_entities=self.total_entities,
            error_code=self.error_code,
            created_at=self.created_at,
            started_at=self.started_at,
            completed_at=self.completed_at,
            lead_time_ms=lead_time_ms,
        )


def _to_record(row: Task) -> TaskRecord:
    return TaskRecord(
        id=row.id,
        status=row.status,
        progress=row.progress,
        file_ext=row.file_ext,
        file_size_bytes=row.file_size_bytes,
        total_entities=row.total_entities,
        error_code=row.error_code,
        created_at=row.created_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
        updated_at=row.updated_at,
    )


class TaskRepository(Protocol):
    async def create(
        self,
        task_id: uuid.UUID,
        file_ext: str,
        file_size_bytes: int,
    ) -> TaskRecord: ...

    async def get(self, task_id: uuid.UUID) -> TaskRecord | None: ...

    async def mark_failed_from_pending(self, task_id: uuid.UUID, error_code: str) -> bool: ...

    async def claim_for_processing(self, task_id: uuid.UUID) -> bool: ...

    async def update_progress(self, task_id: uuid.UUID, progress: int) -> None: ...

    async def mark_completed(self, task_id: uuid.UUID, total_entities: int) -> bool: ...

    async def mark_failed(self, task_id: uuid.UUID, error_code: str) -> bool: ...


class PostgresTaskRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def create(
        self,
        task_id: uuid.UUID,
        file_ext: str,
        file_size_bytes: int,
    ) -> TaskRecord:
        now = datetime.now(timezone.utc)
        async with self._session_factory() as session:
            row = Task(
                id=task_id,
                status=TaskStatus.PENDING,
                progress=0,
                file_ext=file_ext,
                file_size_bytes=file_size_bytes,
                total_entities=0,
                error_code=None,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.commit()
            return _to_record(row)

    async def get(self, task_id: uuid.UUID) -> TaskRecord | None:
        async with self._session_factory() as session:
            stmt = select(Task).where(Task.id == task_id)
            row = (await session.execute(stmt)).scalar_one_or_none()
            return _to_record(row) if row is not None else None

    async def mark_failed_from_pending(self, task_id: uuid.UUID, error_code: str) -> bool:
        now = datetime.now(timezone.utc)
        async with self._session_factory() as session:
            stmt = (
                update(Task)
                .where(Task.id == task_id, Task.status == TaskStatus.PENDING)
                .values(
                    status=TaskStatus.FAILED,
                    error_code=error_code,
                    completed_at=now,
                    updated_at=now,
                )
            )
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount)

    async def claim_for_processing(self, task_id: uuid.UUID) -> bool:
        now = datetime.now(timezone.utc)
        async with self._session_factory() as session:
            # Атомарный переход защищает от двойной обработки при at-least-once доставке
            stmt = (
                update(Task)
                .where(Task.id == task_id, Task.status == TaskStatus.PENDING)
                .values(
                    status=TaskStatus.PROCESSING,
                    progress=0,
                    started_at=now,
                    updated_at=now,
                )
            )
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount)

    async def update_progress(self, task_id: uuid.UUID, progress: int) -> None:
        clamped = max(0, min(100, int(progress)))
        now = datetime.now(timezone.utc)
        async with self._session_factory() as session:
            stmt = (
                update(Task)
                .where(Task.id == task_id, Task.status == TaskStatus.PROCESSING)
                .values(progress=clamped, updated_at=now)
            )
            await session.execute(stmt)
            await session.commit()

    async def mark_completed(self, task_id: uuid.UUID, total_entities: int) -> bool:
        now = datetime.now(timezone.utc)
        async with self._session_factory() as session:
            stmt = (
                update(Task)
                .where(Task.id == task_id, Task.status == TaskStatus.PROCESSING)
                .values(
                    status=TaskStatus.COMPLETED,
                    progress=100,
                    total_entities=max(0, int(total_entities)),
                    error_code=None,
                    completed_at=now,
                    updated_at=now,
                )
            )
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount)

    async def mark_failed(self, task_id: uuid.UUID, error_code: str) -> bool:
        now = datetime.now(timezone.utc)
        async with self._session_factory() as session:
            stmt = (
                update(Task)
                .where(
                    Task.id == task_id,
                    Task.status.in_([TaskStatus.PENDING, TaskStatus.PROCESSING]),
                )
                .values(
                    status=TaskStatus.FAILED,
                    error_code=error_code,
                    completed_at=now,
                    updated_at=now,
                )
            )
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount)

from datetime import datetime, timezone
import uuid

import pytest

from src.db.models.task import TaskStatus
from src.engine.loader import RuleCache
from src.queue.rabbitmq import TaskMessage
from src.repositories.task_repository import TaskRecord
from src.storage.file_storage import LocalFileStorage
from src.worker.main import TaskWorker
from tests.conftest import build_default_db_rules


class InMemoryTaskRepository:
    def __init__(self, *, fail_create: bool = False, fail_get: bool = False):
        self.tasks: dict[uuid.UUID, TaskRecord] = {}
        self.progress_history: list[int] = []
        self.fail_create = fail_create
        self.fail_get = fail_get

    async def create(
        self,
        task_id: uuid.UUID,
        file_ext: str,
        file_size_bytes: int,
    ) -> TaskRecord:
        if self.fail_create:
            raise ConnectionRefusedError("Simulated DB outage")
        now = datetime.now(timezone.utc)
        rec = TaskRecord(
            id=task_id,
            status=TaskStatus.PENDING,
            progress=0,
            file_ext=file_ext,
            file_size_bytes=file_size_bytes,
            total_entities=0,
            error_code=None,
            created_at=now,
            started_at=None,
            completed_at=None,
            updated_at=now,
        )
        self.tasks[task_id] = rec
        return rec

    async def get(self, task_id: uuid.UUID) -> TaskRecord | None:
        if self.fail_get:
            raise ConnectionRefusedError("Simulated DB outage")
        return self.tasks.get(task_id)

    async def mark_failed_from_pending(self, task_id: uuid.UUID, error_code: str) -> bool:
        rec = self.tasks.get(task_id)
        if rec is None or rec.status != TaskStatus.PENDING:
            return False
        now = datetime.now(timezone.utc)
        self.tasks[task_id] = TaskRecord(
            **{**rec.__dict__, "status": TaskStatus.FAILED, "error_code": error_code, "completed_at": now, "updated_at": now}
        )
        return True

    async def claim_for_processing(self, task_id: uuid.UUID) -> bool:
        rec = self.tasks.get(task_id)
        if rec is None or rec.status != TaskStatus.PENDING:
            return False
        now = datetime.now(timezone.utc)
        self.tasks[task_id] = TaskRecord(
            **{**rec.__dict__, "status": TaskStatus.PROCESSING, "progress": 0, "started_at": now, "updated_at": now}
        )
        return True

    async def update_progress(self, task_id: uuid.UUID, progress: int) -> None:
        rec = self.tasks.get(task_id)
        if rec is None or rec.status != TaskStatus.PROCESSING:
            return
        clamped = max(0, min(100, int(progress)))
        self.progress_history.append(clamped)
        now = datetime.now(timezone.utc)
        self.tasks[task_id] = TaskRecord(
            **{**rec.__dict__, "progress": clamped, "updated_at": now}
        )

    async def mark_completed(self, task_id: uuid.UUID, total_entities: int) -> bool:
        rec = self.tasks.get(task_id)
        if rec is None or rec.status != TaskStatus.PROCESSING:
            return False
        now = datetime.now(timezone.utc)
        self.tasks[task_id] = TaskRecord(
            **{
                **rec.__dict__,
                "status": TaskStatus.COMPLETED,
                "progress": 100,
                "total_entities": total_entities,
                "error_code": None,
                "completed_at": now,
                "updated_at": now,
            }
        )
        return True

    async def mark_failed(self, task_id: uuid.UUID, error_code: str) -> bool:
        rec = self.tasks.get(task_id)
        if rec is None or rec.status not in (TaskStatus.PENDING, TaskStatus.PROCESSING):
            return False
        now = datetime.now(timezone.utc)
        self.tasks[task_id] = TaskRecord(
            **{**rec.__dict__, "status": TaskStatus.FAILED, "error_code": error_code, "completed_at": now, "updated_at": now}
        )
        return True


def test_task_message_roundtrip_and_validation():
    tid = uuid.uuid4()
    msg = TaskMessage(task_id=tid, request_id="req-123")
    raw = msg.to_bytes()
    assert TaskMessage.from_bytes(raw) == msg

    with pytest.raises(ValueError):
        TaskMessage.from_bytes(b'{"request_id": "abc"}')


@pytest.mark.asyncio
async def test_worker_completes_task_and_is_idempotent(tmp_path):
    repo = InMemoryTaskRepository()
    storage = LocalFileStorage(tmp_path)
    task_id = uuid.uuid4()
    content = "Email: user@example.com\nPhone: +7 999 123-45-67\n".encode("utf-8")
    in_path = storage.input_path(task_id)
    in_path.parent.mkdir(parents=True, exist_ok=True)
    in_path.write_bytes(content)
    await repo.create(task_id, ".txt", len(content))

    async def _rules_loader():
        return build_default_db_rules()

    worker = TaskWorker(
        repository=repo,
        storage=storage,
        rules_loader=_rules_loader,
        cache=RuleCache(),
    )

    msg = TaskMessage(task_id=task_id, request_id="req-1")
    await worker.process_message(msg)

    record = await repo.get(task_id)
    assert record is not None
    assert record.status == TaskStatus.COMPLETED
    assert record.progress == 100
    assert record.total_entities >= 2
    assert storage.has_output(task_id)
    masked = storage.output_path(task_id).read_text(encoding="utf-8")
    assert "user@example.com" not in masked

    # Повторная доставка того же сообщения не перезатирает результат
    completed_at_first = record.completed_at
    await worker.process_message(msg)
    record_after = await repo.get(task_id)
    assert record_after is not None
    assert record_after.completed_at == completed_at_first


@pytest.mark.asyncio
async def test_worker_marks_failed_on_invalid_encoding_without_raising(tmp_path):
    repo = InMemoryTaskRepository()
    storage = LocalFileStorage(tmp_path)
    task_id = uuid.uuid4()
    in_path = storage.input_path(task_id)
    in_path.parent.mkdir(parents=True, exist_ok=True)
    in_path.write_bytes(b"\xff\xfe\xfd")
    await repo.create(task_id, ".txt", 3)

    async def _rules_loader():
        return build_default_db_rules()

    worker = TaskWorker(
        repository=repo,
        storage=storage,
        rules_loader=_rules_loader,
        cache=RuleCache(),
    )

    await worker.process_message(TaskMessage(task_id=task_id))

    record = await repo.get(task_id)
    assert record is not None
    assert record.status == TaskStatus.FAILED
    assert record.error_code == "INVALID_ENCODING"
    assert not storage.output_tmp_path(task_id).exists()
    assert not storage.has_output(task_id)


@pytest.mark.asyncio
async def test_worker_marks_failed_when_input_file_missing(tmp_path):
    repo = InMemoryTaskRepository()
    storage = LocalFileStorage(tmp_path)
    task_id = uuid.uuid4()
    await repo.create(task_id, ".txt", 10)

    async def _rules_loader():
        return build_default_db_rules()

    worker = TaskWorker(
        repository=repo,
        storage=storage,
        rules_loader=_rules_loader,
        cache=RuleCache(),
    )

    await worker.process_message(TaskMessage(task_id=task_id))

    record = await repo.get(task_id)
    assert record is not None
    assert record.status == TaskStatus.FAILED
    assert record.error_code == "INPUT_FILE_MISSING"

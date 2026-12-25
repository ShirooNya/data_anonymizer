import uuid

import httpx
import pytest

from src.api.dependencies import get_file_storage, get_task_publisher, get_task_repository
from src.db.models.task import TaskStatus
from src.engine.loader import RuleCache
from src.main import app
from src.queue.rabbitmq import TaskMessage
from src.storage.file_storage import LocalFileStorage
from src.worker.main import TaskWorker
from tests.conftest import build_default_db_rules
from tests.unit.test_task_worker import InMemoryTaskRepository


class FakeTaskQueuePublisher:
    def __init__(self, *, fail_publish: bool = False):
        self.published: list[TaskMessage] = []
        self.fail_publish = fail_publish

    async def publish(self, message: TaskMessage) -> None:
        if self.fail_publish:
            raise ConnectionError("Simulated RabbitMQ outage")
        self.published.append(message)

    async def ping(self) -> bool:
        return not self.fail_publish

    async def close(self) -> None:
        return None


@pytest.fixture
def task_env(tmp_path):
    repo = InMemoryTaskRepository()
    storage = LocalFileStorage(tmp_path)
    publisher = FakeTaskQueuePublisher()

    app.dependency_overrides[get_task_repository] = lambda: repo
    app.dependency_overrides[get_file_storage] = lambda: storage
    app.dependency_overrides[get_task_publisher] = lambda: publisher
    try:
        yield repo, storage, publisher
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_upload_process_status_and_download_flow(task_env):
    repo, storage, publisher = task_env
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Имя файла содержит ПДн — убеждаемся, что оно не попадает ни на диск, ни в Content-Disposition
        upload_resp = await client.post(
            "/api/v1/tasks/upload",
            files={"file": ("Иванов_паспорт_1234.txt", b"Email: ivan@example.com\n", "text/plain")},
        )
        assert upload_resp.status_code == 202
        body = upload_resp.json()
        task_id = uuid.UUID(body["task_id"])
        assert body["status"] == "PENDING"
        assert body["file_ext"] == ".txt"
        assert len(publisher.published) == 1
        assert publisher.published[0].task_id == task_id

        # Пока задача PENDING — download возвращает 409
        not_ready = await client.get(f"/api/v1/tasks/{task_id}/download")
        assert not_ready.status_code == 409

        # Прогоняем воркер напрямую поверх тех же фейковых репозитория и хранилища
        async def _rules_loader():
            return build_default_db_rules()

        worker = TaskWorker(
            repository=repo,
            storage=storage,
            rules_loader=_rules_loader,
            cache=RuleCache(),
        )
        await worker.process_message(publisher.published[0])

        status_resp = await client.get(f"/api/v1/tasks/{task_id}")
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["status"] == "COMPLETED"
        assert status_body["progress"] == 100
        assert status_body["total_entities"] >= 1
        assert status_body["lead_time_ms"] is not None

        dl_resp = await client.get(f"/api/v1/tasks/{task_id}/download")
        assert dl_resp.status_code == 200
        assert "ivan@example.com" not in dl_resp.text
        cd = dl_resp.headers.get("content-disposition", "")
        assert "Иванов" not in cd
        assert f"masked_{task_id}.txt" in cd


@pytest.mark.asyncio
async def test_upload_rejects_unsupported_extension_and_empty_file(task_env):
    _, _, publisher = task_env
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        bad_ext = await client.post(
            "/api/v1/tasks/upload",
            files={"file": ("malware.exe", b"abc", "application/octet-stream")},
        )
        assert bad_ext.status_code == 400

        empty = await client.post(
            "/api/v1/tasks/upload",
            files={"file": ("empty.txt", b"", "text/plain")},
        )
        assert empty.status_code == 400
        assert publisher.published == []


@pytest.mark.asyncio
async def test_upload_queue_outage_marks_failed_and_cleans_file(tmp_path):
    repo = InMemoryTaskRepository()
    storage = LocalFileStorage(tmp_path)
    publisher = FakeTaskQueuePublisher(fail_publish=True)

    app.dependency_overrides[get_task_repository] = lambda: repo
    app.dependency_overrides[get_file_storage] = lambda: storage
    app.dependency_overrides[get_task_publisher] = lambda: publisher
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/tasks/upload",
                files={"file": ("data.txt", b"hello ivan@example.com", "text/plain")},
            )
            assert resp.status_code == 503
            assert len(repo.tasks) == 1
            record = next(iter(repo.tasks.values()))
            assert record.status == TaskStatus.FAILED
            assert record.error_code == "QUEUE_UNAVAILABLE"
            assert not storage.has_input(record.id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_task_status_and_download_404_for_unknown_task(task_env):
    transport = httpx.ASGITransport(app=app)
    unknown_id = uuid.uuid4()
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get(f"/api/v1/tasks/{unknown_id}")).status_code == 404
        assert (await client.get(f"/api/v1/tasks/{unknown_id}/download")).status_code == 404

import io
import uuid

import pytest

from src.storage.file_storage import EmptyFileError, FileTooLargeError, LocalFileStorage


class _BytesAsyncReader:
    def __init__(self, data: bytes, chunk_size: int = 8):
        self._buf = io.BytesIO(data)
        self._chunk_size = chunk_size

    async def read(self, size: int = -1) -> bytes:
        n = self._chunk_size if size == -1 else min(size, self._chunk_size)
        return self._buf.read(n)


@pytest.mark.asyncio
async def test_local_storage_saves_commits_and_cleans_up(tmp_path):
    storage = LocalFileStorage(tmp_path)
    task_id = uuid.uuid4()

    written = await storage.save_upload(
        task_id,
        _BytesAsyncReader(b"hello world"),
        max_bytes=1024,
    )
    assert written == 11
    assert storage.has_input(task_id)
    assert storage.input_path(task_id).read_bytes() == b"hello world"
    assert storage.input_path(task_id).parent.name == str(task_id)

    tmp_out = storage.output_tmp_path(task_id)
    tmp_out.write_bytes(b"masked")
    assert not storage.has_output(task_id)

    storage.commit_output_tmp(task_id)
    assert storage.has_output(task_id)
    assert storage.output_path(task_id).read_bytes() == b"masked"
    assert not tmp_out.exists()

    storage.cleanup_task(task_id)
    assert not storage.has_input(task_id)
    assert not storage.has_output(task_id)


@pytest.mark.asyncio
async def test_local_storage_rejects_empty_and_cleans_partial_dir(tmp_path):
    storage = LocalFileStorage(tmp_path)
    task_id = uuid.uuid4()

    with pytest.raises(EmptyFileError):
        await storage.save_upload(task_id, _BytesAsyncReader(b""), max_bytes=100)

    assert not storage.input_path(task_id).parent.exists()


@pytest.mark.asyncio
async def test_local_storage_rejects_oversized_and_cleans_partial_file(tmp_path):
    storage = LocalFileStorage(tmp_path)
    task_id = uuid.uuid4()

    with pytest.raises(FileTooLargeError):
        await storage.save_upload(task_id, _BytesAsyncReader(b"0123456789abcdef"), max_bytes=10)

    assert not storage.has_input(task_id)
    assert not storage.input_path(task_id).parent.exists()

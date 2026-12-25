import asyncio
import os
from pathlib import Path
import shutil
from typing import Protocol
import uuid


class FileStorageError(Exception):
    """Базовая ошибка хранилища файлов."""


class FileTooLargeError(FileStorageError):
    """Размер загружаемого файла превышает лимит."""


class EmptyFileError(FileStorageError):
    """Загружен пустой файл."""


class AsyncChunkReader(Protocol):
    async def read(self, size: int = -1) -> bytes: ...


class FileStorage(Protocol):
    def input_path(self, task_id: uuid.UUID) -> Path: ...

    def output_path(self, task_id: uuid.UUID) -> Path: ...

    def output_tmp_path(self, task_id: uuid.UUID) -> Path: ...

    async def save_upload(
        self,
        task_id: uuid.UUID,
        reader: AsyncChunkReader,
        max_bytes: int,
        chunk_size: int = 65536,
    ) -> int: ...

    def has_input(self, task_id: uuid.UUID) -> bool: ...

    def has_output(self, task_id: uuid.UUID) -> bool: ...

    def commit_output_tmp(self, task_id: uuid.UUID) -> None: ...

    def remove_output_tmp(self, task_id: uuid.UUID) -> None: ...

    def cleanup_task(self, task_id: uuid.UUID) -> None: ...


class LocalFileStorage:
    """Локальное хранилище файлов задач на общем volume (путь строго по task_id)."""

    def __init__(self, base_dir: str | Path):
        self._base_dir = Path(base_dir).resolve()

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def _task_dir(self, task_id: uuid.UUID) -> Path:
        # Имя директории всегда формируется из UUID — исходное имя файла не попадает в путь
        target = (self._base_dir / str(task_id)).resolve()
        if target.parent != self._base_dir:
            raise FileStorageError("Invalid task storage path")
        return target

    def input_path(self, task_id: uuid.UUID) -> Path:
        return self._task_dir(task_id) / "input"

    def output_path(self, task_id: uuid.UUID) -> Path:
        return self._task_dir(task_id) / "output"

    def output_tmp_path(self, task_id: uuid.UUID) -> Path:
        return self._task_dir(task_id) / "output.tmp"

    async def save_upload(
        self,
        task_id: uuid.UUID,
        reader: AsyncChunkReader,
        max_bytes: int,
        chunk_size: int = 65536,
    ) -> int:
        task_dir = self._task_dir(task_id)
        input_file = task_dir / "input"
        await asyncio.to_thread(task_dir.mkdir, parents=True, exist_ok=True)

        total_bytes = 0
        try:
            fh = await asyncio.to_thread(open, input_file, "wb")
            try:
                while True:
                    chunk = await reader.read(chunk_size)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise FileTooLargeError("Upload exceeds maximum allowed size")
                    await asyncio.to_thread(fh.write, chunk)
            finally:
                await asyncio.to_thread(fh.close)

            if total_bytes == 0:
                raise EmptyFileError("Uploaded file is empty")
            return total_bytes
        except Exception:
            self.cleanup_task(task_id)
            raise

    def has_input(self, task_id: uuid.UUID) -> bool:
        return self.input_path(task_id).is_file()

    def has_output(self, task_id: uuid.UUID) -> bool:
        return self.output_path(task_id).is_file()

    def commit_output_tmp(self, task_id: uuid.UUID) -> None:
        # Атомарный rename в пределах одной ФС исключает отдачу недописанного файла
        os.replace(self.output_tmp_path(task_id), self.output_path(task_id))

    def remove_output_tmp(self, task_id: uuid.UUID) -> None:
        tmp = self.output_tmp_path(task_id)
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    def cleanup_task(self, task_id: uuid.UUID) -> None:
        task_dir = self._task_dir(task_id)
        if task_dir.exists():
            shutil.rmtree(task_dir, ignore_errors=True)

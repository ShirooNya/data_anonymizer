import asyncio
from collections.abc import Awaitable, Callable
import csv
from pathlib import Path

from src.engine.masker import DataMasker
from src.engine.patterns import MaskingRuleConfig

ProgressCallback = Callable[[int], Awaitable[None]]


class LineTooLongError(Exception):
    """Одна строка или ячейка файла превышает безопасный лимит длины."""


def _compute_progress(processed_bytes: int, total_bytes: int) -> int:
    if total_bytes <= 0:
        return 100
    pct = int((processed_bytes / total_bytes) * 100)
    return max(0, min(99, pct))


def _mask_chunk_sync(masker: DataMasker, text: str) -> tuple[str, int]:
    result = masker.mask_text(text)
    return result.masked_text, len(result.entities)


def _mask_csv_rows_sync(
    masker: DataMasker,
    rows: list[list[str]],
    max_line_chars: int,
) -> tuple[list[list[str]], int]:
    masked_rows: list[list[str]] = []
    total_entities = 0
    for row in rows:
        masked_row: list[str] = []
        for cell in row:
            if len(cell) > max_line_chars:
                raise LineTooLongError("CSV cell exceeds maximum allowed length")
            if not cell:
                masked_row.append(cell)
                continue
            result = masker.mask_text(cell)
            masked_row.append(result.masked_text)
            total_entities += len(result.entities)
        masked_rows.append(masked_row)
    return masked_rows, total_entities


async def mask_file_streaming(
    input_path: Path,
    output_tmp_path: Path,
    *,
    file_ext: str,
    rules: tuple[MaskingRuleConfig, ...],
    chunk_chars: int = 65536,
    max_line_chars: int = 1024 * 1024,
    progress_step: int = 10,
    on_progress: ProgressCallback | None = None,
) -> int:
    """Потоково маскирует .txt или .csv файл во временный файл, возвращая число сущностей."""
    masker = DataMasker(rules=rules)
    total_bytes = input_path.stat().st_size
    total_entities = 0
    last_reported_progress = -1

    async def _maybe_report(raw_pos: int) -> None:
        nonlocal last_reported_progress
        if on_progress is None:
            return
        pct = _compute_progress(raw_pos, total_bytes)
        if pct - last_reported_progress >= progress_step:
            last_reported_progress = pct
            await on_progress(pct)

    output_tmp_path.parent.mkdir(parents=True, exist_ok=True)

    if file_ext == ".txt":
        with (
            open(input_path, "r", encoding="utf-8", errors="strict", newline="") as text_in,
            open(output_tmp_path, "w", encoding="utf-8", newline="") as text_out,
        ):
            # Используем буферизованное построчное чтение: не рвёт UTF-8 и сущности на границах чанков
            buffer: list[str] = []
            buffer_len = 0

            async def _flush_txt_buffer() -> None:
                nonlocal buffer, buffer_len, total_entities
                if not buffer:
                    return
                chunk = "".join(buffer)
                buffer = []
                buffer_len = 0
                masked, count = await asyncio.to_thread(_mask_chunk_sync, masker, chunk)
                total_entities += count
                text_out.write(masked)

            while True:
                line = text_in.readline(max_line_chars + 1)
                if not line:
                    break
                if len(line) > max_line_chars:
                    raise LineTooLongError("Text line exceeds maximum allowed length")
                buffer.append(line)
                buffer_len += len(line)
                if buffer_len >= chunk_chars:
                    await _flush_txt_buffer()
                    await _maybe_report(text_in.buffer.tell())

            await _flush_txt_buffer()
            text_out.flush()
        return total_entities

    if file_ext == ".csv":
        with (
            open(input_path, "r", encoding="utf-8", errors="strict", newline="") as csv_in,
            open(output_tmp_path, "w", encoding="utf-8", newline="") as csv_out,
        ):
            reader = csv.reader(csv_in)
            writer = csv.writer(csv_out)
            row_buffer: list[list[str]] = []
            row_buffer_chars = 0

            async def _flush_csv_buffer() -> None:
                nonlocal row_buffer, row_buffer_chars, total_entities
                if not row_buffer:
                    return
                batch = row_buffer
                row_buffer = []
                row_buffer_chars = 0
                masked_rows, count = await asyncio.to_thread(
                    _mask_csv_rows_sync,
                    masker,
                    batch,
                    max_line_chars,
                )
                total_entities += count
                writer.writerows(masked_rows)

            for row in reader:
                row_len = sum(len(cell) for cell in row)
                if row_len > max_line_chars * 4:
                    raise LineTooLongError("CSV row exceeds maximum allowed length")
                row_buffer.append(row)
                row_buffer_chars += row_len
                if row_buffer_chars >= chunk_chars:
                    await _flush_csv_buffer()
                    await _maybe_report(csv_in.buffer.tell())

            await _flush_csv_buffer()
            csv_out.flush()
        return total_entities

    raise ValueError(f"Unsupported file extension: {file_ext}")

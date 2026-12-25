import pytest

from src.engine.patterns import DEFAULT_RULES
from src.services.file_masker import LineTooLongError, mask_file_streaming


@pytest.mark.asyncio
async def test_mask_txt_preserves_entities_across_small_chunk_boundaries(tmp_path):
    input_path = tmp_path / "input.txt"
    output_path = tmp_path / "output.tmp"

    lines = [
        f"Пользователь {i}: почта ivan{i}@example.com, телефон +7 999 123-45-67\n"
        for i in range(40)
    ]
    input_path.write_text("".join(lines), encoding="utf-8")

    reported: list[int] = []

    async def _on_progress(pct: int) -> None:
        reported.append(pct)

    total = await mask_file_streaming(
        input_path,
        output_path,
        file_ext=".txt",
        rules=DEFAULT_RULES,
        chunk_chars=64,
        max_line_chars=4096,
        progress_step=10,
        on_progress=_on_progress,
    )

    masked = output_path.read_text(encoding="utf-8")
    assert total >= 80
    assert "ivan0@example.com" not in masked
    assert "ivan39@example.com" not in masked
    assert "+7 999 123-45-67" not in masked
    assert reported
    assert reported == sorted(reported)
    assert all(0 <= p < 100 for p in reported)


@pytest.mark.asyncio
async def test_mask_txt_rejects_oversized_single_line(tmp_path):
    input_path = tmp_path / "long.txt"
    output_path = tmp_path / "output.tmp"
    input_path.write_text("a" * 5000, encoding="utf-8")

    with pytest.raises(LineTooLongError):
        await mask_file_streaming(
            input_path,
            output_path,
            file_ext=".txt",
            rules=DEFAULT_RULES,
            chunk_chars=1024,
            max_line_chars=100,
        )


@pytest.mark.asyncio
async def test_mask_txt_raises_on_invalid_utf8(tmp_path):
    input_path = tmp_path / "bad.txt"
    output_path = tmp_path / "output.tmp"
    input_path.write_bytes(b"hello \xff\xfe world")

    with pytest.raises(UnicodeDecodeError):
        await mask_file_streaming(
            input_path,
            output_path,
            file_ext=".txt",
            rules=DEFAULT_RULES,
        )


@pytest.mark.asyncio
async def test_mask_csv_preserves_multiline_quoted_cells(tmp_path):
    input_path = tmp_path / "input.csv"
    output_path = tmp_path / "output.tmp"
    content = (
        'name,contact,note\n'
        '"Иван","ivan@example.com","первая строка\nвторая строка +7 999 111-22-33"\n'
    )
    input_path.write_text(content, encoding="utf-8")

    total = await mask_file_streaming(
        input_path,
        output_path,
        file_ext=".csv",
        rules=DEFAULT_RULES,
        chunk_chars=32,
        max_line_chars=4096,
    )

    masked = output_path.read_text(encoding="utf-8")
    assert total >= 2
    assert "ivan@example.com" not in masked
    assert "+7 999 111-22-33" not in masked
    assert "первая строка\nвторая строка" in masked

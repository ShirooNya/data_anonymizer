import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from src.cache.mask_cache import MaskResponseCache
from src.db.models.masking_event import MaskingEvent
from src.engine.patterns import EntityType, MaskingStrategy
from src.repositories.stats_repository import (
    MaskingEventCreate,
    PostgresStatsRepository,
    build_entity_breakdown_query,
    build_stats_response,
    build_summary_query,
)
from src.schemas.mask import MaskedEntitySchema, MaskResponse
from src.services.stats_service import InvalidStatsRangeError, StatsService
from tests.conftest import FakeRedis, InMemoryStatsRepository


def test_build_stats_response_handles_empty_and_zero_cache_lookups():
    stats = build_stats_response(
        total_requests=0,
        total_texts_processed=0,
        total_entities_detected=0,
        entities_by_type={},
        cache_hits=0,
        cache_misses=0,
        cache_bypasses=0,
        avg_latency_ms=0.0,
        p95_latency_ms=0.0,
    )
    assert stats.total_requests == 0
    assert stats.avg_entities_per_request == 0.0
    assert stats.cache.hit_ratio == 0.0
    assert stats.latency_ms.avg == 0.0
    assert stats.latency_ms.p95 == 0.0

    only_bypass = build_stats_response(
        total_requests=3,
        total_texts_processed=5,
        total_entities_detected=7,
        entities_by_type={"EMAIL": 7},
        cache_hits=0,
        cache_misses=0,
        cache_bypasses=3,
        avg_latency_ms=2.3456,
        p95_latency_ms=4.5678,
    )
    assert only_bypass.cache.hit_ratio == 0.0
    assert only_bypass.avg_entities_per_request == round(7 / 3, 4)
    assert only_bypass.latency_ms.avg == 2.346
    assert only_bypass.latency_ms.p95 == 4.568


def test_postgres_sql_queries_compile_cleanly_for_postgresql_dialect():
    from_dt = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    to_dt = datetime(2026, 12, 17, 23, 59, tzinfo=timezone.utc)

    summary_sql = str(
        build_summary_query(from_dt, to_dt).compile(dialect=postgresql.dialect())
    )
    assert "percentile_cont" in summary_sql.lower()
    assert "within group" in summary_sql.lower()
    assert "filter (where" in summary_sql.lower()
    assert "masking_events.created_at >=" in summary_sql
    assert "masking_events.created_at <=" in summary_sql

    breakdown_sql = str(
        build_entity_breakdown_query(from_dt, to_dt).compile(dialect=postgresql.dialect())
    )
    assert "jsonb_each_text" in breakdown_sql.lower()
    assert "lateral" in breakdown_sql.lower()
    assert "group by" in breakdown_sql.lower()


async def test_postgres_stats_repository_record_and_read_with_session_factory():
    added_rows: list[MaskingEvent] = []
    committed = False
    executed_statements: list[object] = []

    class _FakeResult:
        def __init__(self, *, one_row=None, all_rows=None):
            self._one = one_row
            self._all = all_rows or []

        def one(self):
            return self._one

        def all(self):
            return self._all

    class _FakeAsyncSession:
        def __init__(self, responses: list[_FakeResult]):
            self._responses = responses

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def add(self, obj: MaskingEvent) -> None:
            added_rows.append(obj)

        async def commit(self) -> None:
            nonlocal committed
            committed = True

        async def execute(self, stmt):
            executed_statements.append(stmt)
            return self._responses.pop(0)

    responses = [
        _FakeResult(
            one_row=SimpleNamespace(
                total_requests=4,
                total_texts_processed=6,
                total_entities_detected=3,
                cache_hits=1,
                cache_misses=2,
                cache_bypasses=1,
                avg_latency_ms=3.5,
                p95_latency_ms=8.2,
            )
        ),
        _FakeResult(
            all_rows=[
                SimpleNamespace(entity_type="EMAIL", cnt=2),
                SimpleNamespace(entity_type="PHONE", cnt=1),
            ]
        ),
    ]

    repo = PostgresStatsRepository(session_factory=lambda: _FakeAsyncSession(responses))

    await repo.record_event(
        MaskingEventCreate(
            request_id="req-1",
            operation_type="text",
            batch_size=1,
            total_entities=2,
            entity_counts={"EMAIL": 2},
            cache_status="MISS",
            rules_source="db",
            rules_version="v1",
            processing_time_ms=4.1,
        )
    )
    assert committed is True
    assert len(added_rows) == 1
    assert isinstance(added_rows[0], MaskingEvent)
    assert added_rows[0].entity_counts == {"EMAIL": 2}

    stats = await repo.get_stats()
    assert len(executed_statements) == 2
    assert stats.total_requests == 4
    assert stats.total_texts_processed == 6
    assert stats.entities_by_type == {"EMAIL": 2, "PHONE": 1}
    assert stats.cache.hit_ratio == round(1 / 3, 4)
    assert stats.latency_ms.p95 == 8.2

    # При 0 найденных сущностей второй SQL-запрос с jsonb_each_text не должен выполняться
    executed_statements.clear()
    empty_responses = [
        _FakeResult(
            one_row=SimpleNamespace(
                total_requests=0,
                total_texts_processed=0,
                total_entities_detected=0,
                cache_hits=0,
                cache_misses=0,
                cache_bypasses=0,
                avg_latency_ms=0.0,
                p95_latency_ms=0.0,
            )
        )
    ]
    empty_repo = PostgresStatsRepository(
        session_factory=lambda: _FakeAsyncSession(empty_responses)
    )
    empty_stats = await empty_repo.get_stats()
    assert len(executed_statements) == 1
    assert empty_stats.entities_by_type == {}


async def test_stats_service_validates_range_normalizes_tz_and_fails_open(caplog):
    repo = InMemoryStatsRepository()
    service = StatsService(repo)

    t0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    await service.record_event_safe(
        MaskingEventCreate(
            request_id="req-tz",
            operation_type="text",
            batch_size=1,
            total_entities=1,
            entity_counts={"EMAIL": 1},
            cache_status="MISS",
            rules_source="db",
            rules_version="v1",
            processing_time_ms=2.0,
            created_at=t0,
        )
    )

    # 10:00 UTC == 15:00 UTC+5
    tz_ekb = timezone(timedelta(hours=5))
    stats = await service.get_stats(
        from_dt=datetime(2026, 12, 17, 15, 0, tzinfo=tz_ekb),
        to_dt=datetime(2026, 12, 17, 15, 0, tzinfo=tz_ekb),
    )
    assert stats.total_requests == 1

    # Наивный datetime трактуется как UTC
    stats_naive = await service.get_stats(
        from_dt=datetime(2026, 12, 17, 10, 0),
        to_dt=datetime(2026, 12, 17, 10, 0),
    )
    assert stats_naive.total_requests == 1

    with pytest.raises(InvalidStatsRangeError):
        await service.get_stats(
            from_dt=t0 + timedelta(minutes=1),
            to_dt=t0,
        )

    # Fail-open при падении БД на записи
    down_repo = InMemoryStatsRepository(fail_writes=True)
    down_service = StatsService(down_repo)
    with caplog.at_level(logging.WARNING):
        await down_service.record_event_safe(
            MaskingEventCreate(
                request_id="req-fail",
                operation_type="text",
                batch_size=1,
                total_entities=0,
                entity_counts={},
                cache_status="BYPASS",
                rules_source="fallback",
                rules_version="fallback",
                processing_time_ms=1.1,
            )
        )
    assert any("Failed to persist masking audit event" in r.message for r in caplog.records)


async def test_mask_cache_entry_reads_legacy_unwrapped_redis_payload():
    fake_redis = FakeRedis()
    cache = MaskResponseCache(client=fake_redis, ttl_seconds=60, enabled=True)

    legacy = MaskResponse(
        masked_text="a***@gmail.com",
        detected_entities_count=1,
        entities=[
            MaskedEntitySchema(
                type=EntityType.EMAIL,
                start_index=0,
                end_index=14,
                replacement="a***@gmail.com",
                strategy=MaskingStrategy.PARTIAL,
            )
        ],
        processing_time_ms=1.5,
    )
    await fake_redis.set("legacy-key", legacy.model_dump_json(), ex=60)

    entry = await cache.get_text("legacy-key")
    assert entry is not None
    assert entry.payload.masked_text == "a***@gmail.com"
    assert entry.entity_counts == {"EMAIL": 1}

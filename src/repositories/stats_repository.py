from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from sqlalchemy import BigInteger, cast, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.cache.mask_cache import CacheStatus
from src.db.models.masking_event import MaskingEvent
from src.schemas.stats import CacheStatsSchema, LatencyStatsSchema, StatsResponse

OperationType = Literal["text", "batch"]


@dataclass(frozen=True)
class MaskingEventCreate:
    request_id: str | None
    operation_type: OperationType
    batch_size: int
    total_entities: int
    entity_counts: dict[str, int]
    cache_status: CacheStatus
    rules_source: str
    rules_version: str
    processing_time_ms: float
    created_at: datetime | None = None


class StatsRepository(Protocol):
    async def record_event(self, event: MaskingEventCreate) -> None: ...

    async def get_stats(
        self,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
    ) -> StatsResponse: ...


def build_stats_response(
    *,
    total_requests: int,
    total_texts_processed: int,
    total_entities_detected: int,
    entities_by_type: dict[str, int],
    cache_hits: int,
    cache_misses: int,
    cache_bypasses: int,
    avg_latency_ms: float,
    p95_latency_ms: float,
) -> StatsResponse:
    total_cache_lookups = cache_hits + cache_misses
    hit_ratio = (
        round(cache_hits / total_cache_lookups, 4)
        if total_cache_lookups > 0
        else 0.0
    )
    avg_entities = (
        round(total_entities_detected / total_requests, 4)
        if total_requests > 0
        else 0.0
    )
    return StatsResponse(
        total_requests=total_requests,
        total_texts_processed=total_texts_processed,
        total_entities_detected=total_entities_detected,
        avg_entities_per_request=avg_entities,
        entities_by_type=entities_by_type,
        cache=CacheStatsSchema(
            hits=cache_hits,
            misses=cache_misses,
            bypasses=cache_bypasses,
            hit_ratio=hit_ratio,
        ),
        latency_ms=LatencyStatsSchema(
            avg=round(avg_latency_ms, 3),
            p95=round(p95_latency_ms, 3),
        ),
    )


def _build_time_filters(
    from_dt: datetime | None,
    to_dt: datetime | None,
) -> list:
    filters = []
    if from_dt is not None:
        filters.append(MaskingEvent.created_at >= from_dt)
    if to_dt is not None:
        filters.append(MaskingEvent.created_at <= to_dt)
    return filters


def build_summary_query(
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
):
    filters = _build_time_filters(from_dt, to_dt)
    return select(
        func.count(MaskingEvent.id).label("total_requests"),
        func.coalesce(func.sum(MaskingEvent.batch_size), 0).label("total_texts_processed"),
        func.coalesce(func.sum(MaskingEvent.total_entities), 0).label("total_entities_detected"),
        func.count(MaskingEvent.id)
        .filter(MaskingEvent.cache_status == "HIT")
        .label("cache_hits"),
        func.count(MaskingEvent.id)
        .filter(MaskingEvent.cache_status == "MISS")
        .label("cache_misses"),
        func.count(MaskingEvent.id)
        .filter(MaskingEvent.cache_status == "BYPASS")
        .label("cache_bypasses"),
        func.coalesce(func.avg(MaskingEvent.processing_time_ms), 0.0).label("avg_latency_ms"),
        func.coalesce(
            func.percentile_cont(0.95).within_group(MaskingEvent.processing_time_ms),
            0.0,
        ).label("p95_latency_ms"),
    ).where(*filters)


def build_entity_breakdown_query(
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
):
    filters = _build_time_filters(from_dt, to_dt)
    kv = (
        func.jsonb_each_text(MaskingEvent.entity_counts)
        .table_valued("key", "value")
        .lateral("kv")
    )
    total_col = func.sum(cast(kv.c.value, BigInteger)).label("cnt")
    return (
        select(kv.c.key.label("entity_type"), total_col)
        .select_from(MaskingEvent)
        .join(kv, true())
        .where(*filters)
        .group_by(kv.c.key)
        .order_by(total_col.desc(), kv.c.key.asc())
    )


class PostgresStatsRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def record_event(self, event: MaskingEventCreate) -> None:
        # Открываем собственную сессию, т.к. запись вызывается в BackgroundTasks после закрытия get_db()
        async with self._session_factory() as session:
            row = MaskingEvent(
                request_id=event.request_id,
                operation_type=event.operation_type,
                batch_size=event.batch_size,
                total_entities=event.total_entities,
                entity_counts=dict(event.entity_counts),
                cache_status=event.cache_status,
                rules_source=event.rules_source,
                rules_version=event.rules_version,
                processing_time_ms=event.processing_time_ms,
            )
            if event.created_at is not None:
                row.created_at = event.created_at
            session.add(row)
            await session.commit()

    async def get_stats(
        self,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
    ) -> StatsResponse:
        async with self._session_factory() as session:
            summary_row = (
                await session.execute(build_summary_query(from_dt, to_dt))
            ).one()

            total_requests = int(summary_row.total_requests or 0)
            total_entities = int(summary_row.total_entities_detected or 0)

            entities_by_type: dict[str, int] = {}
            if total_requests > 0 and total_entities > 0:
                breakdown_rows = (
                    await session.execute(build_entity_breakdown_query(from_dt, to_dt))
                ).all()
                entities_by_type = {
                    str(row.entity_type): int(row.cnt) for row in breakdown_rows
                }

            return build_stats_response(
                total_requests=total_requests,
                total_texts_processed=int(summary_row.total_texts_processed or 0),
                total_entities_detected=total_entities,
                entities_by_type=entities_by_type,
                cache_hits=int(summary_row.cache_hits or 0),
                cache_misses=int(summary_row.cache_misses or 0),
                cache_bypasses=int(summary_row.cache_bypasses or 0),
                avg_latency_ms=float(summary_row.avg_latency_ms or 0.0),
                p95_latency_ms=float(summary_row.p95_latency_ms or 0.0),
            )

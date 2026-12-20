from collections import Counter
import math
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from types import SimpleNamespace

os.environ.setdefault("POSTGRES_USER", "test_user")
os.environ.setdefault("POSTGRES_PASSWORD", "test_password")
os.environ.setdefault("POSTGRES_DB", "test_db")

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.elements import TextClause

from src.api.dependencies import get_mask_cache, get_stats_repository
from src.cache.mask_cache import MaskResponseCache
from src.db.models.rule import MaskingRule
from src.db.session import get_db
from src.engine.loader import rule_cache
from src.engine.patterns import DEFAULT_RULES, MaskingStrategy, ValidatorType
from src.main import app
from src.repositories.stats_repository import MaskingEventCreate, build_stats_response
from src.schemas.stats import StatsResponse


class _FakePgError(Exception):
    def __init__(self, sqlstate: str, message: str):
        super().__init__(message)
        self.sqlstate = sqlstate


class _FakeScalarsResult:
    def __init__(self, items: list[MaskingRule]):
        self._items = items

    def all(self) -> list[MaskingRule]:
        return list(self._items)


class _FakeExecuteResult:
    def __init__(self, items: list[MaskingRule] | None = None):
        self._items = items or []

    def scalars(self) -> _FakeScalarsResult:
        return _FakeScalarsResult(self._items)


class InMemoryRuleSession:
    def __init__(
        self,
        initial_rules: list[MaskingRule] | None = None,
        *,
        fail_queries: bool = False,
        fail_commit_sqlstate: str | None = None,
    ):
        self.rules: dict[uuid.UUID, MaskingRule] = {
            r.id: r for r in (initial_rules or [])
        }
        self.fail_queries = fail_queries
        self.fail_commit_sqlstate = fail_commit_sqlstate
        self.query_count = 0
        self._pending_add: list[MaskingRule] = []
        self._pending_delete: list[MaskingRule] = []
        self._snapshot: dict[uuid.UUID, dict[str, object]] = {}
        self._capture_snapshot()

    def _capture_snapshot(self) -> None:
        self._snapshot = {
            rid: {
                "name": r.name,
                "entity_type": r.entity_type,
                "pattern": r.pattern,
                "validator_type": r.validator_type,
                "strategy": r.strategy,
                "mask_char": r.mask_char,
                "priority": r.priority,
                "is_active": r.is_active,
            }
            for rid, r in self.rules.items()
        }

    async def execute(self, stmt):
        self.query_count += 1
        if self.fail_queries:
            raise ConnectionRefusedError("Simulated database outage")
        if isinstance(stmt, TextClause):
            return SimpleNamespace(scalar=lambda: 1)

        active_only = "is_active IS true" in str(stmt)
        rows = [
            r for r in self.rules.values() if (not active_only or r.is_active)
        ]
        rows.sort(key=lambda r: (-r.priority, r.name))
        return _FakeExecuteResult(rows)

    async def get(self, model, ident: uuid.UUID) -> MaskingRule | None:
        if self.fail_queries:
            raise ConnectionRefusedError("Simulated database outage")
        return self.rules.get(ident)

    def add(self, obj: MaskingRule) -> None:
        now = datetime.now(timezone.utc)
        if obj.id is None:
            obj.id = uuid.uuid4()
        if obj.validator_type is None:
            obj.validator_type = ValidatorType.NONE
        if obj.strategy is None:
            obj.strategy = MaskingStrategy.PARTIAL
        if obj.mask_char is None:
            obj.mask_char = "*"
        if obj.priority is None:
            obj.priority = 0
        if obj.is_active is None:
            obj.is_active = True
        if obj.created_at is None:
            obj.created_at = now
        obj.updated_at = now
        self._pending_add.append(obj)

    async def delete(self, obj: MaskingRule) -> None:
        self._pending_delete.append(obj)

    async def commit(self) -> None:
        if self.fail_commit_sqlstate is not None:
            raise IntegrityError(
                "COMMIT",
                {},
                _FakePgError(self.fail_commit_sqlstate, "simulated constraint error"),
            )

        candidate_rules = dict(self.rules)
        for obj in self._pending_delete:
            candidate_rules.pop(obj.id, None)
        for obj in self._pending_add:
            candidate_rules[obj.id] = obj

        seen_names: set[str] = set()
        for rule in candidate_rules.values():
            if rule.name in seen_names:
                raise IntegrityError(
                    "UNIQUE",
                    {},
                    _FakePgError("23505", f"duplicate key value: {rule.name}"),
                )
            seen_names.add(rule.name)

        now = datetime.now(timezone.utc)
        for rule in candidate_rules.values():
            rule.updated_at = now

        self.rules = candidate_rules
        self._pending_add.clear()
        self._pending_delete.clear()
        self._capture_snapshot()

    async def refresh(self, obj: MaskingRule) -> None:
        return None

    async def rollback(self) -> None:
        self._pending_add.clear()
        self._pending_delete.clear()
        for rid, state in self._snapshot.items():
            if rid in self.rules:
                for field, value in state.items():
                    setattr(self.rules[rid], field, value)


def build_default_db_rules() -> list[MaskingRule]:
    now = datetime.now(timezone.utc)
    return [
        MaskingRule(
            id=uuid.uuid4(),
            name=rule.name,
            entity_type=rule.entity_type,
            pattern=rule.pattern.pattern,
            validator_type=rule.validator,
            strategy=rule.strategy,
            mask_char=rule.mask_char,
            priority=rule.priority,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        for rule in DEFAULT_RULES
    ]


class FakeRedis:
    def __init__(
        self,
        *,
        fail_operations: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.fail_operations = fail_operations
        self._clock = clock
        self.store: dict[str, tuple[str, float | None]] = {}
        self.last_ttl: dict[str, int | None] = {}
        self.get_calls = 0
        self.set_calls = 0
        self.ping_calls = 0
        self.closed = False

    def _raise_if_failed(self) -> None:
        if self.fail_operations:
            raise RedisConnectionError("Simulated Redis outage")

    async def get(self, name: str) -> str | None:
        self.get_calls += 1
        self._raise_if_failed()
        entry = self.store.get(name)
        if entry is None:
            return None
        value, expires_at = entry
        if expires_at is not None and self._clock() >= expires_at:
            self.store.pop(name, None)
            return None
        return value

    async def set(self, name: str, value: str, ex: int | None = None) -> bool:
        self.set_calls += 1
        self._raise_if_failed()
        expires_at = self._clock() + ex if ex is not None else None
        self.store[name] = (value, expires_at)
        self.last_ttl[name] = ex
        return True

    async def ping(self) -> bool:
        self.ping_calls += 1
        self._raise_if_failed()
        return True

    async def aclose(self) -> None:
        self.closed = True

    def keys(self) -> list[str]:
        now = self._clock()
        return [
            key
            for key, (_, expires_at) in list(self.store.items())
            if expires_at is None or now < expires_at
        ]


@pytest.fixture(autouse=True)
def reset_rule_cache():
    rule_cache.invalidate()
    yield
    rule_cache.invalidate()


@pytest.fixture
def fake_db() -> InMemoryRuleSession:
    return InMemoryRuleSession(build_default_db_rules())


@pytest.fixture
def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def fake_mask_cache(fake_redis: FakeRedis) -> MaskResponseCache:
    return MaskResponseCache(client=fake_redis, ttl_seconds=300, enabled=True)


def _percentile_cont(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = percentile * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


class InMemoryStatsRepository:
    def __init__(
        self,
        *,
        fail_writes: bool = False,
        fail_reads: bool = False,
    ):
        self.events: list[MaskingEventCreate] = []
        self.fail_writes = fail_writes
        self.fail_reads = fail_reads

    async def record_event(self, event: MaskingEventCreate) -> None:
        if self.fail_writes:
            raise ConnectionRefusedError("Simulated database outage on stats write")
        ts = event.created_at or datetime.now(timezone.utc)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        else:
            ts = ts.astimezone(timezone.utc)
        stored = MaskingEventCreate(
            request_id=event.request_id,
            operation_type=event.operation_type,
            batch_size=event.batch_size,
            total_entities=event.total_entities,
            entity_counts=dict(event.entity_counts),
            cache_status=event.cache_status,
            rules_source=event.rules_source,
            rules_version=event.rules_version,
            processing_time_ms=event.processing_time_ms,
            created_at=ts,
        )
        self.events.append(stored)

    async def get_stats(
        self,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
    ) -> StatsResponse:
        if self.fail_reads:
            raise ConnectionRefusedError("Simulated database outage on stats read")

        filtered = [
            e
            for e in self.events
            if e.created_at is not None
            and (from_dt is None or e.created_at >= from_dt)
            and (to_dt is None or e.created_at <= to_dt)
        ]

        total_requests = len(filtered)
        total_texts = sum(e.batch_size for e in filtered)
        total_entities = sum(e.total_entities for e in filtered)
        cache_hits = sum(1 for e in filtered if e.cache_status == "HIT")
        cache_misses = sum(1 for e in filtered if e.cache_status == "MISS")
        cache_bypasses = sum(1 for e in filtered if e.cache_status == "BYPASS")

        latencies = [e.processing_time_ms for e in filtered]
        avg_latency = (sum(latencies) / total_requests) if total_requests > 0 else 0.0
        p95_latency = _percentile_cont(latencies, 0.95)

        counts: Counter[str] = Counter()
        for event in filtered:
            counts.update(event.entity_counts)
        entities_by_type = dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))

        return build_stats_response(
            total_requests=total_requests,
            total_texts_processed=total_texts,
            total_entities_detected=total_entities,
            entities_by_type=entities_by_type,
            cache_hits=cache_hits,
            cache_misses=cache_misses,
            cache_bypasses=cache_bypasses,
            avg_latency_ms=avg_latency,
            p95_latency_ms=p95_latency,
        )


@pytest.fixture
def fake_stats_repo() -> InMemoryStatsRepository:
    return InMemoryStatsRepository()


@pytest.fixture
async def api_client(
    fake_db: InMemoryRuleSession,
    fake_mask_cache: MaskResponseCache,
    fake_stats_repo: InMemoryStatsRepository,
) -> AsyncIterator[httpx.AsyncClient]:
    async def _override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_mask_cache] = lambda: fake_mask_cache
    app.dependency_overrides[get_stats_repository] = lambda: fake_stats_repo
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
async def degraded_api_client(
    fake_mask_cache: MaskResponseCache,
) -> AsyncIterator[httpx.AsyncClient]:
    down_db = InMemoryRuleSession(fail_queries=True)
    down_stats_repo = InMemoryStatsRepository(fail_writes=True, fail_reads=True)

    async def _override_get_db():
        yield down_db

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_mask_cache] = lambda: fake_mask_cache
    app.dependency_overrides[get_stats_repository] = lambda: down_stats_repo
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
async def redis_down_api_client(
    fake_db: InMemoryRuleSession,
    fake_stats_repo: InMemoryStatsRepository,
) -> AsyncIterator[httpx.AsyncClient]:
    down_redis = FakeRedis(fail_operations=True)
    down_cache = MaskResponseCache(client=down_redis, ttl_seconds=300, enabled=True)

    async def _override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_mask_cache] = lambda: down_cache
    app.dependency_overrides[get_stats_repository] = lambda: fake_stats_repo
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()

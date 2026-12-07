import asyncio
import json
import logging
import uuid
from types import SimpleNamespace

from src.core.logging import JsonLogFormatter
from src.engine.loader import RuleCache
from src.engine.patterns import DEFAULT_RULES, EntityType, MaskingStrategy, ValidatorType


def _make_record(
    name: str = "custom-token",
    pattern: str = r"TOK-\d{4}",
    priority: int = 50,
    strategy: MaskingStrategy = MaskingStrategy.FULL,
):
    return SimpleNamespace(
        id=uuid.uuid4(),
        name=name,
        entity_type=EntityType.CUSTOM,
        pattern=pattern,
        validator_type=ValidatorType.NONE,
        strategy=strategy,
        mask_char="*",
        priority=priority,
    )


async def test_cache_hit_and_ttl_expiration():
    now = 100.0
    cache = RuleCache(ttl_seconds=60.0, fallback_ttl_seconds=10.0, clock=lambda: now)
    calls = 0

    async def loader():
        nonlocal calls
        calls += 1
        return [_make_record()]

    first = await cache.get_rules(loader)
    second = await cache.get_rules(loader)
    assert calls == 1
    assert first.source == "database"
    assert first == second

    now = 161.0
    await cache.get_rules(loader)
    assert calls == 2


async def test_cache_invalidate_forces_reload_and_updates_version():
    cache = RuleCache(ttl_seconds=60.0)
    pattern = r"TOK-\d{4}"

    async def loader():
        return [_make_record(pattern=pattern)]

    snap1 = await cache.get_rules(loader)
    pattern = r"KEY-\d{6}"
    cache.invalidate()
    snap2 = await cache.get_rules(loader)

    assert snap1.version != snap2.version
    assert snap2.rules[0].pattern.pattern == r"KEY-\d{6}"


async def test_cache_deduplicates_concurrent_loads():
    cache = RuleCache(ttl_seconds=60.0)
    calls = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def loader():
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return [_make_record()]

    t1 = asyncio.create_task(cache.get_rules(loader))
    await started.wait()
    t2 = asyncio.create_task(cache.get_rules(loader))
    t3 = asyncio.create_task(cache.get_rules(loader))
    await asyncio.sleep(0)
    release.set()

    snaps = await asyncio.gather(t1, t2, t3)
    assert calls == 1
    assert snaps[0] == snaps[1] == snaps[2]


async def test_invalidation_during_inflight_load_prevents_stale_cache():
    cache = RuleCache(ttl_seconds=60.0)
    started = asyncio.Event()
    release = asyncio.Event()
    version = 1

    async def loader():
        if version == 1:
            started.set()
            await release.wait()
            return [_make_record(pattern=r"OLD-\d+")]
        return [_make_record(pattern=r"NEW-\d+")]

    inflight = asyncio.create_task(cache.get_rules(loader))
    await started.wait()
    version = 2
    cache.invalidate()
    release.set()
    await inflight

    fresh = await cache.get_rules(loader)
    assert fresh.rules[0].pattern.pattern == r"NEW-\d+"


async def test_db_failure_uses_fallback_with_negative_ttl_and_logs_warning(caplog):
    now = 0.0
    cache = RuleCache(ttl_seconds=60.0, fallback_ttl_seconds=10.0, clock=lambda: now)
    calls = 0

    async def failing_loader():
        nonlocal calls
        calls += 1
        raise ConnectionRefusedError("secret-db-password-must-not-leak")

    with caplog.at_level(logging.WARNING, logger="src.engine.loader"):
        snap1 = await cache.get_rules(failing_loader)
        snap2 = await cache.get_rules(failing_loader)

    assert calls == 1
    assert snap1.source == "fallback"
    assert snap1.rules == DEFAULT_RULES
    assert snap2 == snap1
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    assert "secret-db-password-must-not-leak" not in caplog.text

    now = 11.0
    await cache.get_rules(failing_loader)
    assert calls == 2


async def test_unsafe_db_rule_is_skipped_with_warning(caplog):
    cache = RuleCache(ttl_seconds=60.0)

    async def loader():
        return [
            _make_record(name="bad-redos", pattern=r"(a+)+$"),
            _make_record(name="good-rule", pattern=r"INV-\d{6}"),
        ]

    with caplog.at_level(logging.WARNING, logger="src.engine.loader"):
        snap = await cache.get_rules(loader)

    assert snap.source == "database"
    assert len(snap.rules) == 1
    assert snap.rules[0].name == "good-rule"
    assert any(getattr(r, "rule_name", None) == "bad-redos" for r in caplog.records)


async def test_empty_db_uses_default_fallback():
    cache = RuleCache(ttl_seconds=60.0)

    async def loader():
        return []

    snap = await cache.get_rules(loader)
    assert snap.source == "fallback"
    assert snap.rules == DEFAULT_RULES


def test_json_log_formatter_strips_disallowed_pii_fields():
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Request done",
        args=(),
        exc_info=None,
    )
    record.request_id = "req-123"
    record.status_code = 200
    record.text = "artem@gmail.com +79991234567"
    record.body = "secret payload"

    parsed = json.loads(formatter.format(record))
    assert parsed["request_id"] == "req-123"
    assert parsed["status_code"] == 200
    assert "text" not in parsed
    assert "body" not in parsed
    assert "artem@gmail.com" not in json.dumps(parsed)

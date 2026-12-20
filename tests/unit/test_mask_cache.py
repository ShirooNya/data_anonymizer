from src.cache.mask_cache import (
    MaskResponseCache,
    build_batch_cache_key,
    build_mask_cache_key,
)
from src.cache.redis_client import close_redis_client
from src.engine.patterns import EntityType, MaskingStrategy
from src.schemas.mask import (
    BatchMaskItemResponse,
    BatchMaskRequest,
    BatchMaskResponse,
    MaskRequest,
    MaskResponse,
)
from tests.conftest import FakeRedis


def test_build_mask_cache_key_hides_pii_and_normalizes_entity_types():
    req1 = MaskRequest(
        text="Почта secret.user@example.com, тел +7 (999) 123-45-67",
        strategy=MaskingStrategy.PARTIAL,
        entity_types=[EntityType.PHONE, EntityType.EMAIL, EntityType.PHONE],
    )
    req2 = MaskRequest(
        text="Почта secret.user@example.com, тел +7 (999) 123-45-67",
        strategy=MaskingStrategy.PARTIAL,
        entity_types=[EntityType.EMAIL, EntityType.PHONE],
    )

    key1 = build_mask_cache_key(req1, rules_version="abc123")
    key2 = build_mask_cache_key(req2, rules_version="abc123")

    assert key1 == key2
    assert key1.startswith("sda:mask:text:vabc123:")
    assert "secret.user@example.com" not in key1
    assert "123-45-67" not in key1


def test_build_mask_cache_key_varies_by_request_params_and_rules_version():
    base = MaskRequest(text="artem@gmail.com")
    diff_strategy = MaskRequest(text="artem@gmail.com", strategy=MaskingStrategy.FULL)
    diff_char = MaskRequest(text="artem@gmail.com", mask_char="#")
    diff_meta = MaskRequest(text="artem@gmail.com", return_metadata=False)

    k_base = build_mask_cache_key(base, rules_version="v1")
    assert k_base != build_mask_cache_key(diff_strategy, rules_version="v1")
    assert k_base != build_mask_cache_key(diff_char, rules_version="v1")
    assert k_base != build_mask_cache_key(diff_meta, rules_version="v1")
    assert k_base != build_mask_cache_key(base, rules_version="v2")


def test_build_batch_cache_key_respects_order():
    req1 = BatchMaskRequest(texts=["one@example.com", "two@example.com"])
    req2 = BatchMaskRequest(texts=["two@example.com", "one@example.com"])

    key1 = build_batch_cache_key(req1, rules_version="v1")
    key2 = build_batch_cache_key(req2, rules_version="v1")

    assert key1 != key2
    assert "one@example.com" not in key1
    assert key1.startswith("sda:mask:batch:vv1:")


async def test_mask_response_cache_set_get_and_ttl_expiration():
    now = 100.0
    fake_redis = FakeRedis(clock=lambda: now)
    cache = MaskResponseCache(client=fake_redis, ttl_seconds=60, enabled=True)

    payload = MaskResponse(
        masked_text="a***@gmail.com",
        detected_entities_count=1,
        entities=None,
        processing_time_ms=1.25,
    )

    assert await cache.get_text("k1") is None
    assert await cache.set_text("k1", payload, entity_counts={"EMAIL": 1}) is True
    assert fake_redis.last_ttl["k1"] == 60

    hit = await cache.get_text("k1")
    assert hit is not None
    assert hit.payload.masked_text == "a***@gmail.com"
    assert hit.entity_counts == {"EMAIL": 1}

    # Сдвигаем время за границу TTL — запись должна протухнуть
    now += 61.0
    assert await cache.get_text("k1") is None

    status = cache.status()
    assert status["hits"] == 1
    assert status["misses"] == 2
    assert status["errors"] == 0


async def test_mask_response_cache_batch_roundtrip():
    fake_redis = FakeRedis()
    cache = MaskResponseCache(client=fake_redis, ttl_seconds=120, enabled=True)
    batch = BatchMaskResponse(
        results=[BatchMaskItemResponse(masked_text="a***@gmail.com", detected_entities_count=1)],
        total_detected_entities=1,
        processing_time_ms=2.5,
    )

    assert await cache.set_batch("b1", batch, entity_counts={"EMAIL": 1}) is True
    loaded = await cache.get_batch("b1")
    assert loaded is not None
    assert loaded.payload.total_detected_entities == 1
    assert loaded.payload.results[0].masked_text == "a***@gmail.com"
    assert loaded.entity_counts == {"EMAIL": 1}


async def test_mask_response_cache_fail_open_on_redis_error_and_corrupted_json():
    broken_redis = FakeRedis(fail_operations=True)
    cache = MaskResponseCache(client=broken_redis, ttl_seconds=60, enabled=True)
    payload = MaskResponse(
        masked_text="x",
        detected_entities_count=0,
        processing_time_ms=0.1,
    )

    assert await cache.get_text("k1") is None
    assert await cache.set_text("k1", payload) is False
    assert await cache.ping() is False
    assert cache.status()["errors"] == 3

    # Испорченный JSON в Redis не ломает запрос — трактуется как промах
    corrupted_redis = FakeRedis()
    await corrupted_redis.set("bad-key", "{not-valid-json")
    corrupted_cache = MaskResponseCache(client=corrupted_redis, ttl_seconds=60, enabled=True)
    assert await corrupted_cache.get_text("bad-key") is None
    assert corrupted_cache.status()["errors"] == 1


async def test_mask_response_cache_disabled_and_close_client():
    fake_redis = FakeRedis()
    cache = MaskResponseCache(client=fake_redis, ttl_seconds=60, enabled=False)
    payload = MaskResponse(masked_text="x", detected_entities_count=0, processing_time_ms=0.1)

    assert cache.is_active is False
    assert await cache.get_text("k1") is None
    assert await cache.set_text("k1", payload) is False
    assert await cache.ping() is False
    assert fake_redis.get_calls == 0
    assert fake_redis.set_calls == 0

    await close_redis_client(fake_redis)
    assert fake_redis.closed is True
    await close_redis_client(None)

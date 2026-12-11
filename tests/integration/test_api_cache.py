from unittest.mock import patch

from src.engine.masker import DataMasker


async def test_mask_text_cache_miss_then_hit_and_zero_pii_in_keys(api_client, fake_redis):
    payload = {
        "text": "Клиент artem.secret@gmail.com, тел +7 (999) 123-45-67",
        "strategy": "PARTIAL",
    }

    first = await api_client.post("/api/v1/mask/text", json=payload)
    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["cached"] is False
    assert fake_redis.set_calls == 1

    # Проверяем инвариант Zero PII: сырые персональные данные не попадают в имена ключей Redis
    stored_keys = fake_redis.keys()
    assert len(stored_keys) == 1
    assert "artem.secret@gmail.com" not in stored_keys[0]
    assert "123-45-67" not in stored_keys[0]
    assert f":v{first.headers['X-Rules-Version']}:" in stored_keys[0]

    # На повторном запросе движок DataMasker вообще не должен вызываться
    with patch.object(
        DataMasker,
        "mask_text",
        side_effect=AssertionError("Engine should not be called on cache HIT"),
    ):
        second = await api_client.post("/api/v1/mask/text", json=payload)

    assert second.status_code == 200
    assert second.headers["X-Cache"] == "HIT"
    assert second.json()["cached"] is True
    assert second.json()["masked_text"] == first.json()["masked_text"]
    assert second.json()["detected_entities_count"] == first.json()["detected_entities_count"]


async def test_mask_text_bypass_when_use_cache_false(api_client, fake_redis):
    payload = {"text": "artem@gmail.com", "use_cache": False}

    resp = await api_client.post("/api/v1/mask/text", json=payload)
    assert resp.status_code == 200
    assert resp.headers["X-Cache"] == "BYPASS"
    assert resp.json()["cached"] is False
    assert fake_redis.get_calls == 0
    assert fake_redis.set_calls == 0


async def test_mask_text_zero_matches_is_cached_when_db_rules_active(api_client, fake_redis):
    payload = {"text": "Обычный текст без персональных данных"}

    first = await api_client.post("/api/v1/mask/text", json=payload)
    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["detected_entities_count"] == 0

    second = await api_client.post("/api/v1/mask/text", json=payload)
    assert second.status_code == 200
    assert second.headers["X-Cache"] == "HIT"
    assert second.json()["cached"] is True
    assert len(fake_redis.keys()) == 1


async def test_mask_batch_cache_miss_then_hit(api_client, fake_redis):
    payload = {
        "texts": [
            "Почта artem@gmail.com",
            "Тел +7 (999) 123-45-67",
        ],
        "strategy": "FULL",
    }

    first = await api_client.post("/api/v1/mask/batch", json=payload)
    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["cached"] is False

    second = await api_client.post("/api/v1/mask/batch", json=payload)
    assert second.status_code == 200
    assert second.headers["X-Cache"] == "HIT"
    assert second.json()["cached"] is True
    assert second.json()["results"] == first.json()["results"]
    assert len(fake_redis.keys()) == 1


async def test_rules_crud_invalidates_response_cache_by_version(api_client, fake_redis):
    text_req = {"text": "Секретный токен TOK-987654"}

    r1 = await api_client.post("/api/v1/mask/text", json=text_req)
    assert r1.headers["X-Cache"] == "MISS"
    assert r1.json()["masked_text"] == "Секретный токен TOK-987654"

    r2 = await api_client.post("/api/v1/mask/text", json=text_req)
    assert r2.headers["X-Cache"] == "HIT"

    # Добавляем новое правило — версия правил меняется, старый кэш перестаёт матчиться
    create = await api_client.post(
        "/api/v1/rules",
        json={
            "name": "Token Rule",
            "entity_type": "CUSTOM",
            "pattern": r"TOK-\d{6}",
            "strategy": "FULL",
            "priority": 90,
            "is_active": True,
        },
    )
    assert create.status_code == 201

    r3 = await api_client.post("/api/v1/mask/text", json=text_req)
    assert r3.status_code == 200
    assert r3.headers["X-Cache"] == "MISS"
    assert r3.headers["X-Rules-Version"] != r1.headers["X-Rules-Version"]
    assert r3.json()["masked_text"] == "Секретный токен [REDACTED_CUSTOM]"
    assert r3.json()["cached"] is False


async def test_fallback_rules_bypass_redis_cache(degraded_api_client, fake_redis):
    resp = await degraded_api_client.post(
        "/api/v1/mask/text",
        json={"text": "artem@gmail.com"},
    )
    assert resp.status_code == 200
    assert resp.headers["X-Rules-Source"] == "fallback"
    assert resp.headers["X-Cache"] == "BYPASS"
    assert resp.json()["cached"] is False
    # При fallback-правилах ничего не читается и не пишется в Redis
    assert fake_redis.get_calls == 0
    assert fake_redis.set_calls == 0
    assert fake_redis.keys() == []


async def test_fail_open_and_health_degraded_when_redis_down(redis_down_api_client):
    text_resp = await redis_down_api_client.post(
        "/api/v1/mask/text",
        json={"text": "Почта artem@gmail.com"},
    )
    assert text_resp.status_code == 200
    assert text_resp.headers["X-Cache"] == "MISS"
    assert text_resp.json()["masked_text"] == "Почта a***@gmail.com"
    assert text_resp.json()["cached"] is False

    batch_resp = await redis_down_api_client.post(
        "/api/v1/mask/batch",
        json={"texts": ["artem@gmail.com"]},
    )
    assert batch_resp.status_code == 200
    assert batch_resp.json()["cached"] is False

    health = await redis_down_api_client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "degraded"
    assert body["database"] == "up"
    assert body["redis"] == "down"
    assert body["response_cache"]["errors"] > 0


async def test_health_reports_redis_up_and_cache_stats(api_client):
    await api_client.post("/api/v1/mask/text", json={"text": "artem@gmail.com"})
    await api_client.post("/api/v1/mask/text", json={"text": "artem@gmail.com"})

    health = await api_client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["database"] == "up"
    assert body["redis"] == "up"
    assert body["response_cache"]["hits"] == 1
    assert body["response_cache"]["misses"] == 1
    assert body["response_cache"]["hit_rate"] == 0.5

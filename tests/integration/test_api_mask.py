from src.engine.patterns import EntityType, MaskingStrategy


async def test_mask_text_success(api_client, fake_db):
    response = await api_client.post(
        "/api/v1/mask/text",
        json={
            "text": "Почта artem@gmail.com, тел +7 (999) 123-45-67",
            "strategy": "PARTIAL",
            "return_metadata": True,
        },
    )

    assert response.status_code == 200
    assert response.headers["X-Rules-Source"] == "database"
    assert response.headers["X-Rules-Version"]
    assert response.headers["X-Request-ID"]
    assert response.headers["X-Process-Time-Ms"]

    data = response.json()
    assert data["masked_text"] == "Почта a***@gmail.com, тел +7 (999) ***-**-67"
    assert data["detected_entities_count"] == 2
    assert len(data["entities"]) == 2
    assert all(e["strategy"] == "PARTIAL" for e in data["entities"])

    # Повторный запрос берёт правила из кэша без нового обращения к БД
    await api_client.post("/api/v1/mask/text", json={"text": "artem@gmail.com"})
    assert fake_db.query_count == 1


async def test_mask_text_uses_per_rule_strategy_when_omitted(api_client, fake_db):
    for rule in fake_db.rules.values():
        if rule.entity_type == EntityType.EMAIL:
            rule.strategy = MaskingStrategy.FULL
        elif rule.entity_type == EntityType.PHONE:
            rule.strategy = MaskingStrategy.PARTIAL
            rule.mask_char = "#"

    response = await api_client.post(
        "/api/v1/mask/text",
        json={"text": "artem@gmail.com +7 (999) 123-45-67"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["masked_text"] == "[REDACTED_EMAIL] +7 (999) ###-##-67"
    assert [e["strategy"] for e in data["entities"]] == ["FULL", "PARTIAL"]


async def test_mask_text_entity_types_filter(api_client):
    response = await api_client.post(
        "/api/v1/mask/text",
        json={
            "text": "Почта artem@gmail.com, тел +7 (999) 123-45-67",
            "entity_types": ["EMAIL"],
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["masked_text"] == "Почта a***@gmail.com, тел +7 (999) 123-45-67"
    assert data["detected_entities_count"] == 1


async def test_mask_text_without_metadata(api_client):
    response = await api_client.post(
        "/api/v1/mask/text",
        json={"text": "artem@gmail.com", "return_metadata": False},
    )
    assert response.status_code == 200
    assert response.json()["entities"] is None


async def test_mask_text_empty_rejected(api_client):
    response = await api_client.post("/api/v1/mask/text", json={"text": ""})
    assert response.status_code == 422


async def test_mask_batch_success(api_client):
    response = await api_client.post(
        "/api/v1/mask/batch",
        json={
            "texts": [
                "Почта artem@gmail.com",
                "Карта 4111-1111-1111-1111 и СНИЛС 112-233-445 95",
            ],
            "strategy": "FULL",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["total_detected_entities"] == 3
    assert data["results"][0]["masked_text"] == "Почта [REDACTED_EMAIL]"
    assert (
        data["results"][1]["masked_text"]
        == "Карта [REDACTED_CREDIT_CARD] и СНИЛС [REDACTED_SNILS]"
    )


async def test_mask_batch_validation_limits(api_client):
    empty_resp = await api_client.post("/api/v1/mask/batch", json={"texts": []})
    assert empty_resp.status_code == 422

    too_many_resp = await api_client.post(
        "/api/v1/mask/batch",
        json={"texts": ["test"] * 101},
    )
    assert too_many_resp.status_code == 422


async def test_request_id_propagation_and_sanitization(api_client):
    ok = await api_client.post(
        "/api/v1/mask/text",
        json={"text": "hello"},
        headers={"X-Request-ID": "trace-42_ok"},
    )
    assert ok.headers["X-Request-ID"] == "trace-42_ok"

    bad = await api_client.post(
        "/api/v1/mask/text",
        json={"text": "hello"},
        headers={"X-Request-ID": "bad header with spaces!"},
    )
    assert bad.headers["X-Request-ID"] != "bad header with spaces!"
    assert len(bad.headers["X-Request-ID"]) == 32


async def test_health_ok(api_client):
    healthy = await api_client.get("/health")
    assert healthy.status_code == 200
    assert healthy.json()["status"] == "ok"
    assert healthy.json()["database"] == "up"


async def test_health_and_fallback_when_db_down(degraded_api_client):
    degraded_mask = await degraded_api_client.post(
        "/api/v1/mask/text",
        json={"text": "artem@gmail.com"},
    )
    assert degraded_mask.status_code == 200
    assert degraded_mask.headers["X-Rules-Source"] == "fallback"
    assert degraded_mask.json()["masked_text"] == "a***@gmail.com"

    degraded_health = await degraded_api_client.get("/health")
    assert degraded_health.status_code == 200
    body = degraded_health.json()
    assert body["status"] == "degraded"
    assert body["database"] == "down"
    assert body["rules_cache"]["source"] == "fallback"

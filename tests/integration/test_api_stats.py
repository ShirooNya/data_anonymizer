from datetime import datetime, timedelta, timezone

from src.repositories.stats_repository import MaskingEventCreate


async def test_stats_empty_database_returns_zeroed_schema(api_client):
    resp = await api_client.get("/api/v1/stats")
    assert resp.status_code == 200
    assert resp.json() == {
        "total_requests": 0,
        "total_texts_processed": 0,
        "total_entities_detected": 0,
        "avg_entities_per_request": 0.0,
        "entities_by_type": {},
        "cache": {
            "hits": 0,
            "misses": 0,
            "bypasses": 0,
            "hit_ratio": 0.0,
        },
        "latency_ms": {
            "avg": 0.0,
            "p95": 0.0,
        },
    }


async def test_stats_records_text_and_batch_events_with_cache_and_zero_pii(
    api_client,
    fake_stats_repo,
):
    secret_email = "secret.client@example.com"
    secret_phone = "+7 (999) 123-45-67"

    # 1) /mask/text -> MISS (2 сущности: EMAIL + PHONE)
    r1 = await api_client.post(
        "/api/v1/mask/text",
        json={"text": f"Почта {secret_email}, тел {secret_phone}"},
        headers={"X-Request-ID": "req-text-miss"},
    )
    assert r1.status_code == 200
    assert r1.headers["X-Cache"] == "MISS"

    # 2) Повторный /mask/text -> HIT (те же 2 сущности)
    r2 = await api_client.post(
        "/api/v1/mask/text",
        json={"text": f"Почта {secret_email}, тел {secret_phone}"},
        headers={"X-Request-ID": "req-text-hit"},
    )
    assert r2.status_code == 200
    assert r2.headers["X-Cache"] == "HIT"

    # 3) /mask/text с use_cache=False и 0 ПДн -> BYPASS
    r3 = await api_client.post(
        "/api/v1/mask/text",
        json={"text": "Обычный текст без персональных данных", "use_cache": False},
        headers={"X-Request-ID": "req-text-bypass"},
    )
    assert r3.status_code == 200
    assert r3.headers["X-Cache"] == "BYPASS"

    # 4) /mask/batch (2 текста: 1 EMAIL + 1 PHONE) -> MISS
    r4 = await api_client.post(
        "/api/v1/mask/batch",
        json={
            "texts": [
                f"Почта {secret_email}",
                f"Тел {secret_phone}",
            ]
        },
        headers={"X-Request-ID": "req-batch-miss"},
    )
    assert r4.status_code == 200
    assert r4.headers["X-Cache"] == "MISS"

    # Проверяем сохранённые события: request_id проставлен, Zero PII соблюдён
    assert len(fake_stats_repo.events) == 4
    assert [e.request_id for e in fake_stats_repo.events] == [
        "req-text-miss",
        "req-text-hit",
        "req-text-bypass",
        "req-batch-miss",
    ]
    serialized_events = repr(fake_stats_repo.events)
    assert secret_email not in serialized_events
    assert "123-45-67" not in serialized_events

    stats_resp = await api_client.get("/api/v1/stats")
    assert stats_resp.status_code == 200
    body = stats_resp.json()

    assert body["total_requests"] == 4
    assert body["total_texts_processed"] == 5  # 1 + 1 + 1 + 2
    assert body["total_entities_detected"] == 6  # 2 + 2 + 0 + 2
    assert body["avg_entities_per_request"] == 1.5
    assert body["entities_by_type"] == {"EMAIL": 3, "PHONE": 3}
    assert body["cache"] == {
        "hits": 1,
        "misses": 2,
        "bypasses": 1,
        "hit_ratio": round(1 / 3, 4),
    }
    assert body["latency_ms"]["avg"] >= 0.0
    assert body["latency_ms"]["p95"] >= 0.0


async def test_stats_preserves_entity_counts_on_cache_hit_without_metadata(api_client):
    text_payload = {
        "text": "Почта artem@gmail.com, тел +7 (999) 123-45-67",
        "return_metadata": False,
    }
    first = await api_client.post("/api/v1/mask/text", json=text_payload)
    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["entities"] is None

    second = await api_client.post("/api/v1/mask/text", json=text_payload)
    assert second.status_code == 200
    assert second.headers["X-Cache"] == "HIT"
    assert second.json()["entities"] is None

    batch_payload = {
        "texts": ["Почта artem@gmail.com", "Без данных"],
        "return_metadata": False,
    }
    b1 = await api_client.post("/api/v1/mask/batch", json=batch_payload)
    assert b1.headers["X-Cache"] == "MISS"
    b2 = await api_client.post("/api/v1/mask/batch", json=batch_payload)
    assert b2.headers["X-Cache"] == "HIT"

    stats = (await api_client.get("/api/v1/stats")).json()
    assert stats["total_requests"] == 4
    assert stats["total_entities_detected"] == 6  # (2 + 2) + (1 + 1)
    assert stats["entities_by_type"] == {"EMAIL": 4, "PHONE": 2}
    assert sum(stats["entities_by_type"].values()) == stats["total_entities_detected"]


async def test_stats_time_range_filtering_and_validation(api_client, fake_stats_repo):
    t1 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)

    for idx, (ts, ms, status, counts) in enumerate(
        [
            (t1, 10.0, "MISS", {"EMAIL": 1}),
            (t2, 2.0, "HIT", {"PHONE": 2}),
            (t3, 6.0, "MISS", {"EMAIL": 3}),
        ],
        start=1,
    ):
        await fake_stats_repo.record_event(
            MaskingEventCreate(
                request_id=f"r{idx}",
                operation_type="text",
                batch_size=1,
                total_entities=sum(counts.values()),
                entity_counts=counts,
                cache_status=status,
                rules_source="db",
                rules_version="v1",
                processing_time_ms=ms,
                created_at=ts,
            )
        )

    # Берём только среднее событие (t2)
    resp = await api_client.get(
        "/api/v1/stats",
        params={
            "from_dt": (t2 - timedelta(hours=1)).isoformat(),
            "to_dt": (t2 + timedelta(hours=1)).isoformat(),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_requests"] == 1
    assert body["entities_by_type"] == {"PHONE": 2}
    assert body["cache"] == {"hits": 1, "misses": 0, "bypasses": 0, "hit_ratio": 1.0}
    assert body["latency_ms"] == {"avg": 2.0, "p95": 2.0}

    # Проверка p95 на всех трёх событиях [2.0, 6.0, 10.0]: pos = 0.95 * 2 = 1.9 -> 6 + 4*0.9 = 9.6
    all_resp = await api_client.get("/api/v1/stats")
    assert all_resp.status_code == 200
    assert all_resp.json()["latency_ms"] == {"avg": 6.0, "p95": 9.6}

    # Некорректный диапазон from_dt > to_dt -> 422
    bad_resp = await api_client.get(
        "/api/v1/stats",
        params={
            "from_dt": t3.isoformat(),
            "to_dt": t1.isoformat(),
        },
    )
    assert bad_resp.status_code == 422


async def test_stats_fail_open_on_mask_and_503_on_stats_when_db_down(degraded_api_client):
    # Маскирование продолжает работать 200 OK (fail-open), даже если запись события в БД падает
    mask_resp = await degraded_api_client.post(
        "/api/v1/mask/text",
        json={"text": "Почта artem@gmail.com"},
    )
    assert mask_resp.status_code == 200
    assert mask_resp.json()["masked_text"] == "Почта a***@gmail.com"

    # А GET /api/v1/stats при упавшей БД честно возвращает 503, а не фейковые нули
    stats_resp = await degraded_api_client.get("/api/v1/stats")
    assert stats_resp.status_code == 503

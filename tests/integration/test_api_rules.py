import uuid

import httpx
import pytest

from src.main import app


async def test_rules_crud_lifecycle_and_cache_invalidation(api_client):
    # Прогреваем кэш правил
    before = await api_client.post("/api/v1/mask/text", json={"text": "secret API-123456"})
    assert before.json()["masked_text"] == "secret API-123456"
    version_before = before.headers["X-Rules-Version"]

    create_resp = await api_client.post(
        "/api/v1/rules",
        json={
            "name": "Internal API Key",
            "entity_type": "CUSTOM",
            "pattern": r"API-\d{6}",
            "strategy": "FULL",
            "priority": 95,
            "is_active": True,
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    rule_id = created["id"]

    # После создания правила кэш сброшен и новое правило работает сразу
    after_create = await api_client.post("/api/v1/mask/text", json={"text": "secret API-123456"})
    assert after_create.json()["masked_text"] == "secret [REDACTED_CUSTOM]"
    assert after_create.headers["X-Rules-Version"] != version_before

    get_resp = await api_client.get(f"/api/v1/rules/{rule_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["name"] == "Internal API Key"

    patch_resp = await api_client.patch(
        f"/api/v1/rules/{rule_id}",
        json={"is_active": False, "mask_char": "#"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["is_active"] is False

    active_list = await api_client.get("/api/v1/rules", params={"active_only": True})
    assert all(r["id"] != rule_id for r in active_list.json())

    all_list = await api_client.get("/api/v1/rules")
    assert any(r["id"] == rule_id for r in all_list.json())

    after_disable = await api_client.post("/api/v1/mask/text", json={"text": "secret API-123456"})
    assert after_disable.json()["masked_text"] == "secret API-123456"

    del_resp = await api_client.delete(f"/api/v1/rules/{rule_id}")
    assert del_resp.status_code == 204

    missing = await api_client.get(f"/api/v1/rules/{rule_id}")
    assert missing.status_code == 404


async def test_rule_not_found_on_get_patch_delete(api_client):
    unknown = uuid.uuid4()
    assert (await api_client.get(f"/api/v1/rules/{unknown}")).status_code == 404
    assert (await api_client.patch(f"/api/v1/rules/{unknown}", json={"priority": 1})).status_code == 404
    assert (await api_client.delete(f"/api/v1/rules/{unknown}")).status_code == 404


async def test_duplicate_rule_name_returns_409(api_client):
    resp = await api_client.post(
        "/api/v1/rules",
        json={
            "name": "Email (default)",
            "entity_type": "CUSTOM",
            "pattern": r"FOO-\d+",
        },
    )
    assert resp.status_code == 409


async def test_non_unique_integrity_error_is_not_masked_as_409(fake_db):
    from src.db.session import get_db

    fake_db.fail_commit_sqlstate = "23514"  # check_violation

    async def _override():
        yield fake_db

    app.dependency_overrides[get_db] = _override
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/rules",
                json={"name": "Unique Rule", "entity_type": "CUSTOM", "pattern": r"BAR-\d+"},
            )
            assert resp.status_code == 500
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "bad_pattern",
    [
        "[invalid",
        r"(a+)+$",
        r"(a|ab)+",
        r".*",
        r"(foo)\1",
    ],
)
async def test_create_rule_rejects_invalid_and_redos_patterns(api_client, bad_pattern: str):
    resp = await api_client.post(
        "/api/v1/rules",
        json={
            "name": f"Bad {uuid.uuid4()}",
            "entity_type": "CUSTOM",
            "pattern": bad_pattern,
        },
    )
    assert resp.status_code == 422


async def test_patch_rule_rejects_explicit_null_and_allows_empty_body(api_client, fake_db):
    rule_id = next(iter(fake_db.rules))

    null_resp = await api_client.patch(f"/api/v1/rules/{rule_id}", json={"pattern": None})
    assert null_resp.status_code == 422

    noop_resp = await api_client.patch(f"/api/v1/rules/{rule_id}", json={})
    assert noop_resp.status_code == 200
    assert noop_resp.json()["id"] == str(rule_id)


async def test_dry_run_rule_endpoint(api_client):
    resp = await api_client.post(
        "/api/v1/rules/dry-run",
        json={
            "entity_type": "CUSTOM",
            "pattern": r"ORD-\d{5}",
            "strategy": "PARTIAL",
            "mask_char": "#",
            "sample_text": "Заказ ORD-54321 оплачен",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["masked_text"] == "Заказ ######### оплачен"
    assert data["detected_entities_count"] == 1
    assert data["entities"][0]["strategy"] == "PARTIAL"

    redos_resp = await api_client.post(
        "/api/v1/rules/dry-run",
        json={
            "pattern": r"(a+)+$",
            "sample_text": "aaaaaaaaaaaaaaaaaaaa!",
        },
    )
    assert redos_resp.status_code == 422

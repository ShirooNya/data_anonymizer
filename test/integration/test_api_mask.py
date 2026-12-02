from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def test_mask_text_success():
    response = client.post(
        "/api/v1/mask/text",
        json={
            "text": "Почта artem@gmail.com, тел +7 (999) 123-45-67",
            "strategy": "PARTIAL",
            "return_metadata": True,
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["masked_text"] == "Почта a***@gmail.com, тел +7 (999) ***-**-67"
    assert data["detected_entities_count"] == 2
    assert len(data["entities"]) == 2


def test_mask_text_without_metadata():
    response = client.post(
        "/api/v1/mask/text",
        json={"text": "artem@gmail.com", "return_metadata": False},
    )

    assert response.status_code == 200
    assert response.json()["entities"] is None


def test_mask_text_empty_rejected():
    response = client.post("/api/v1/mask/text", json={"text": ""})
    assert response.status_code == 422


def test_mask_batch_success():
    response = client.post(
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
    assert data["results"][1]["masked_text"] == "Карта [REDACTED_CREDIT_CARD] и СНИЛС [REDACTED_SNILS]"


def test_mask_batch_validation_limits():
    empty_resp = client.post("/api/v1/mask/batch", json={"texts": []})
    assert empty_resp.status_code == 422

    too_many_resp = client.post(
        "/api/v1/mask/batch",
        json={"texts": ["test"] * 101},
    )
    assert too_many_resp.status_code == 422
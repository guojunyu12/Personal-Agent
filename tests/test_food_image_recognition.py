"""P2-1 food-image privacy, vision draft and confirmation gate tests."""

from __future__ import annotations

from uuid import uuid4


def _user(prefix: str = "food-image") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


def _reference() -> dict:
    return {
        "image_ref": "object://meal-images/opaque-ref-1",
        "sha256": "a" * 64,
        "content_type": "image/jpeg",
        "size_bytes": 1024,
        "idempotency_key": "image-ref-1",
    }


def _create_reference(client, headers):
    response = client.post("/api/fitness/food-images", json=_reference(), headers=headers)
    assert response.status_code in (200, 201), response.text
    return response.json()["data"]["image"]["id"]


def test_food_image_reference_does_not_return_or_store_original_bytes(client, auth):
    uid = _user()
    response = client.post(
        "/api/fitness/food-images",
        json=_reference(),
        headers=auth(uid),
    )
    assert response.status_code in (200, 201)
    image = response.json()["data"]["image"]
    assert image["sha256"] == "a" * 64
    assert "image_ref" not in image
    assert "bytes" not in image


def test_vision_creates_structured_draft_and_confirmation_writes_log(client, auth, monkeypatch):
    from app.gateway import llm_gateway

    monkeypatch.setattr(
        llm_gateway,
        "vision_json",
        lambda *args, **kwargs: {
            "candidates": [{"name": "鸡胸肉", "estimated_grams": 120, "confidence": 0.91, "nutrition": {"calories": 99999}}],
            "notes": "请确认份量",
            "_mode": "override",
        },
    )
    uid = _user()
    headers = auth(uid)
    image_id = _create_reference(client, headers)
    recognized = client.post(
        f"/api/fitness/food-images/{image_id}/recognize",
        json={"idempotency_key": "recognize-1", "transient_image_url": "data:image/jpeg;base64,transient"},
        headers=headers,
    )
    assert recognized.status_code in (200, 201), recognized.text
    draft = recognized.json()["data"]["draft"]
    assert draft["status"] == "draft"
    candidate = draft["candidates"][0]
    assert candidate["ingredient_id"]
    assert candidate["nutrition_source"] == "ingredient_library"
    assert candidate["nutrition"]["protein_g"] > 0
    assert candidate["nutrition"]["calories"] < 1000
    assert draft["meal_log_id"] is None

    confirmed = client.post(
        f"/api/fitness/food-recognition-drafts/{draft['id']}/confirm",
        json={
            "date": "2026-11-14",
            "meal_type": "lunch",
            "items": [{"ingredient_id": candidate["ingredient_id"], "grams": 120}],
            "notes": "用户确认",
            "idempotency_key": "confirm-1",
        },
        headers=headers,
    )
    assert confirmed.status_code in (200, 201), confirmed.text
    payload = confirmed.json()["data"]
    assert payload["log"]["meal_type"] == "lunch"
    assert payload["log"]["actual_protein_g"] > 0
    assert payload["draft"]["status"] == "confirmed"

    replay = client.post(
        f"/api/fitness/food-recognition-drafts/{draft['id']}/confirm",
        json={
            "date": "2026-11-14",
            "meal_type": "lunch",
            "items": [{"ingredient_id": candidate["ingredient_id"], "grams": 120}],
            "idempotency_key": "confirm-1",
        },
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["idempotent_replay"] is True


def test_vision_fallback_still_requires_manual_confirmation(client, auth, monkeypatch):
    from app.gateway import llm_gateway

    def fail(*args, **kwargs):
        raise TimeoutError("upstream timeout")

    monkeypatch.setattr(llm_gateway, "vision_json", fail)
    uid = _user()
    headers = auth(uid)
    image_id = _create_reference(client, headers)
    response = client.post(
        f"/api/fitness/food-images/{image_id}/recognize",
        json={"idempotency_key": "recognize-fallback", "transient_image_url": "data:image/jpeg;base64,transient"},
        headers=headers,
    )
    assert response.status_code in (200, 201)
    draft = response.json()["data"]["draft"]
    assert draft["status"] == "draft"
    assert draft["vision_mode"] == "mock_fallback"
    assert draft["needs_confirmation"]
    assert draft["nutrition_summary"]["calories"] == 0


def test_food_image_and_draft_are_user_scoped(client, auth, monkeypatch):
    from app.gateway import llm_gateway

    monkeypatch.setattr(llm_gateway, "vision_json", lambda *args, **kwargs: {"candidates": [], "_mode": "mock"})
    owner = _user("owner")
    other = _user("other")
    image_id = _create_reference(client, auth(owner))
    assert client.get(f"/api/fitness/food-images/{image_id}", headers=auth(other)).status_code == 404
    assert client.post(
        f"/api/fitness/food-images/{image_id}/recognize",
        json={"idempotency_key": "cross-user", "transient_image_url": "data:image/jpeg;base64,transient"},
        headers=auth(other),
    ).status_code == 404


def test_invalid_inline_image_payload_is_rejected(client, auth):
    response = client.post(
        "/api/fitness/food-images",
        json={**_reference(), "image_ref": "data:image/jpeg;base64,not-stored"},
        headers=auth(_user()),
    )
    assert response.status_code == 422


def test_multipart_upload_persists_hash_only(client, auth):
    response = client.post(
        "/api/fitness/food-images/upload",
        files={"file": ("meal.jpg", b"not-a-real-image", "image/jpeg")},
        data={"idempotency_key": "multipart-1"},
        headers=auth(_user()),
    )
    assert response.status_code in (200, 201), response.text
    image = response.json()["data"]["image"]
    assert len(image["sha256"]) == 64
    assert image["size_bytes"] == len(b"not-a-real-image")
    assert "image_ref" not in image


def test_persisted_https_reference_drops_query_credentials(client, auth):
    uid = _user()
    response = client.post(
        "/api/fitness/food-images",
        json={**_reference(), "image_ref": "https://cdn.example.test/meal.jpg?signature=secret", "idempotency_key": "https-ref-1"},
        headers=auth(uid),
    )
    assert response.status_code in (200, 201)
    from app.data_access.session import SessionLocal
    from app.data_access import user_scope
    from app.fitness.nutrition_models import FoodImageReference

    with user_scope(uid), SessionLocal() as session:
        row = session.get(FoodImageReference, response.json()["data"]["image"]["id"])
        assert row is not None
        assert row.image_ref == "https://cdn.example.test/meal.jpg"

"""P0-3 contract tests for nutrition targets."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"nutrition-{uuid4().hex[:12]}"


def _payload(key: str = "target-1") -> dict:
    return {
        "calories": 2200,
        "protein_g": 140,
        "carbs_g": 240,
        "fat_g": 70,
        "meals_per_day": 4,
        "allergies": ["花生"],
        "avoid_foods": ["香菜"],
        "effective_date": "2026-11-13",
        "idempotency_key": key,
    }


def test_nutrition_target_can_be_created_read_updated_and_versioned(client, auth):
    uid = _user()
    headers = auth(uid)

    created = client.post("/api/fitness/nutrition/targets", json=_payload(), headers=headers)
    assert created.status_code in (200, 201)
    target = created.json()["data"]["target"]
    target_id = target["id"]
    assert target["calories"] == 2200
    assert target["protein_g"] == 140
    assert target["allergies"] == ["花生"]
    assert "created_at" in target and "updated_at" in target

    replay = client.post("/api/fitness/nutrition/targets", json=_payload(), headers=headers)
    assert replay.status_code == 200
    assert replay.json()["data"]["target"]["id"] == target_id
    assert replay.json()["data"].get("idempotent_replay") is True

    listed = client.get("/api/fitness/nutrition/targets", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["data"]["targets"][0]["id"] == target_id

    updated = client.patch(
        f"/api/fitness/nutrition/targets/{target_id}",
        json={"calories": 2100, "fat_g": 65, "idempotency_key": "target-update-1"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["target"]["calories"] == 2100

    history = client.get("/api/fitness/nutrition/targets/history", headers=headers)
    assert history.status_code == 200
    versions = history.json()["data"].get("targets", history.json()["data"].get("history"))
    assert versions and len(versions) >= 2
    assert any(item["calories"] == 2200 for item in versions)
    assert any(item["calories"] == 2100 for item in versions)


def test_nutrition_target_calculation_endpoint_supports_draft_flow(client, auth):
    uid = _user()
    response = client.post(
        "/api/fitness/nutrition/targets/calculate",
        json={"idempotency_key": "calc-1", "meals_per_day": 3},
        headers=auth(uid),
    )
    assert response.status_code in (200, 201)
    data = response.json()["data"]
    target = data.get("target") or data.get("draft")
    assert target
    assert target["calories"] > 0
    assert target["protein_g"] > 0


def test_nutrition_targets_are_user_scoped_and_validate_values(client, auth):
    owner = _user()
    other = _user()
    created = client.post("/api/fitness/nutrition/targets", json=_payload("owner-target"), headers=auth(owner))
    target_id = created.json()["data"]["target"]["id"]

    assert client.get(f"/api/fitness/nutrition/targets/{target_id}", headers=auth(other)).status_code == 404
    assert client.get("/api/fitness/nutrition/targets", headers=auth(other)).json()["data"]["targets"] == []
    invalid = client.post(
        "/api/fitness/nutrition/targets",
        json={**_payload("invalid"), "calories": 0, "protein_g": -1, "meals_per_day": 0},
        headers=auth(owner),
    )
    assert invalid.status_code == 422

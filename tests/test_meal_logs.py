"""P0-3 contract tests for meal logging and daily summaries."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"meal-log-{uuid4().hex[:12]}"


def _log_payload(key: str = "log-1") -> dict:
    return {
        "date": "2026-11-13",
        "meal_type": "lunch",
        "actual_calories": 650,
        "actual_protein_g": 42,
        "actual_carbs_g": 70,
        "actual_fat_g": 18,
        "portion_grams": 500,
        "image_ref": "uploads/meals/2026-11-13-lunch.jpg",
        "notes": "少油",
        "completed": True,
        "idempotency_key": key,
    }


def test_meal_log_can_be_created_replayed_queried_and_summarized(client, auth):
    uid = _user()
    headers = auth(uid)
    created = client.post("/api/fitness/meals/logs", json=_log_payload(), headers=headers)
    assert created.status_code in (200, 201)
    log = created.json()["data"]["log"]
    assert log["meal_type"] == "lunch"
    assert log["completed"] is True
    assert log["image_ref"].endswith("lunch.jpg")

    replay = client.post("/api/fitness/meals/logs", json=_log_payload(), headers=headers)
    assert replay.status_code == 200
    assert replay.json()["data"]["log"]["id"] == log["id"]
    assert replay.json()["data"].get("idempotent_replay") is True

    history = client.get("/api/fitness/meals/logs", params={"date": "2026-11-13"}, headers=headers)
    assert history.status_code == 200
    assert history.json()["data"]["logs"][0]["id"] == log["id"]

    summary = client.get("/api/fitness/meals/logs/summary", params={"date": "2026-11-13"}, headers=headers)
    assert summary.status_code == 200
    totals = summary.json()["data"]["summary"]
    assert totals["meal_count"] == 1
    assert totals["completed_count"] == 1
    assert totals["calories"] == 650
    assert totals["protein_g"] == 42


def test_meal_logs_are_user_scoped_and_validate_input(client, auth):
    owner = _user()
    other = _user()
    created = client.post("/api/fitness/meals/logs", json=_log_payload("owner-log"), headers=auth(owner))
    assert created.status_code in (200, 201)
    log_id = created.json()["data"]["log"]["id"]

    other_history = client.get("/api/fitness/meals/logs", headers=auth(other))
    assert other_history.status_code == 200
    assert other_history.json()["data"]["logs"] == []
    assert client.get(f"/api/fitness/meals/logs/{log_id}", headers=auth(other)).status_code == 404

    invalid = client.post(
        "/api/fitness/meals/logs",
        json={**_log_payload("invalid-log"), "meal_type": "midnight", "actual_calories": -1, "portion_grams": 0},
        headers=auth(owner),
    )
    assert invalid.status_code == 422


def test_profile_forget_removes_nutrition_records(client, auth):
    uid = _user()
    headers = auth(uid)
    target = client.post(
        "/api/fitness/nutrition/targets",
        json={
            "calories": 2000,
            "protein_g": 120,
            "carbs_g": 220,
            "fat_g": 60,
            "meals_per_day": 3,
            "effective_date": "2026-11-13",
            "idempotency_key": "forget-target",
        },
        headers=headers,
    )
    assert target.status_code in (200, 201)
    log = client.post("/api/fitness/meals/logs", json=_log_payload("forget-log"), headers=headers)
    assert log.status_code in (200, 201)
    forgotten = client.post("/api/fitness/profile/forget", json={"confirm": True}, headers=headers)
    assert forgotten.status_code == 200
    assert client.get("/api/fitness/nutrition/targets", headers=headers).json()["data"]["targets"] == []
    assert client.get("/api/fitness/meals/logs", headers=headers).json()["data"]["logs"] == []

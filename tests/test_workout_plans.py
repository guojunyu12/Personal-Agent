"""P0-2 contract tests for workout plans and prescriptions."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"plan-{uuid4().hex[:12]}"


def _exercise_id(client, auth) -> int:
    response = client.get("/api/fitness/exercises", headers=auth(_user()))
    assert response.status_code == 200
    return response.json()["data"]["exercises"][0]["id"]


def _plan_payload(exercise_id: int, key: str = "plan-1") -> dict:
    return {
        "title": "四周基础力量计划",
        "goal_type": "strength",
        "cycle_weeks": 4,
        "start_date": "2026-11-13",
        "end_date": "2026-12-10",
        "status": "draft",
        "idempotency_key": key,
        "training_days": [
            {
                "week_number": 1,
                "day_number": 1,
                "title": "上肢力量",
                "focus": "推拉基础",
                "prescriptions": [
                    {
                        "exercise_id": exercise_id,
                        "sets": 3,
                        "reps": 8,
                        "weight_kg": 20,
                        "rest_seconds": 90,
                        "intensity": "RPE 7",
                    }
                ],
            }
        ],
    }


def test_plan_can_be_created_read_and_updated_with_prescription(client, auth):
    uid = _user()
    headers = auth(uid)
    exercise_id = _exercise_id(client, auth)

    created = client.post("/api/fitness/workout-plans", json=_plan_payload(exercise_id), headers=headers)
    assert created.status_code == 201
    plan = created.json()["data"]["plan"]
    assert plan["goal_type"] == "strength"
    assert plan["cycle_weeks"] == 4
    assert plan["training_days"][0]["prescriptions"][0]["sets"] == 3
    plan_id = plan["id"]

    duplicate = client.post("/api/fitness/workout-plans", json=_plan_payload(exercise_id), headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json()["data"]["plan"]["id"] == plan_id
    assert duplicate.json()["data"]["idempotent_replay"] is True

    detail = client.get(f"/api/fitness/workout-plans/{plan_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["plan"]["id"] == plan_id

    updated = client.patch(
        f"/api/fitness/workout-plans/{plan_id}",
        json={"title": "已确认力量计划", "status": "active", "idempotency_key": "update-1"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["plan"]["title"] == "已确认力量计划"
    assert updated.json()["data"]["plan"]["status"] == "active"

    replay = client.patch(
        f"/api/fitness/workout-plans/{plan_id}",
        json={"title": "重复请求不应覆盖", "idempotency_key": "update-1"},
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["data"]["plan"]["title"] == "已确认力量计划"

    current = client.get("/api/fitness/workout-plans/current", headers=headers)
    assert current.status_code == 200
    assert current.json()["data"]["plan"]["id"] == plan_id


def test_plan_is_user_scoped_and_invalid_prescriptions_are_rejected(client, auth):
    owner = _user()
    other = _user()
    owner_headers = auth(owner)
    other_headers = auth(other)
    exercise_id = _exercise_id(client, auth)

    created = client.post(
        "/api/fitness/workout-plans",
        json=_plan_payload(exercise_id, key="owner-plan"),
        headers=owner_headers,
    )
    plan_id = created.json()["data"]["plan"]["id"]

    assert client.get(f"/api/fitness/workout-plans/{plan_id}", headers=other_headers).status_code == 404
    assert client.patch(
        f"/api/fitness/workout-plans/{plan_id}",
        json={"title": "越权修改"},
        headers=other_headers,
    ).status_code == 404
    assert client.get("/api/fitness/workout-plans", headers=other_headers).json()["data"]["plans"] == []

    invalid_null = client.patch(
        f"/api/fitness/workout-plans/{plan_id}",
        json={"status": None, "source": None},
        headers=owner_headers,
    )
    assert invalid_null.status_code == 422

    missing_measurement = client.post(
        "/api/fitness/workout-plans",
        json={
            "title": "坏计划",
            "goal_type": "fitness",
            "cycle_weeks": 1,
            "idempotency_key": "bad-measurement",
            "training_days": [{"week_number": 1, "day_number": 1, "title": "训练", "prescriptions": [{"exercise_id": exercise_id, "sets": 3}]}],
        },
        headers=owner_headers,
    )
    assert missing_measurement.status_code == 422

    unknown_exercise = client.post(
        "/api/fitness/workout-plans",
        json=_plan_payload(999999, key="unknown-exercise"),
        headers=owner_headers,
    )
    assert unknown_exercise.status_code == 422


def test_plan_rejects_invalid_date_range(client, auth):
    exercise_id = _exercise_id(client, auth)
    response = client.post(
        "/api/fitness/workout-plans",
        json={**_plan_payload(exercise_id, key="bad-date"), "start_date": "2026-12-10", "end_date": "2026-11-13"},
        headers=auth(_user()),
    )
    assert response.status_code == 422


def test_plan_generation_is_profile_driven_draft_then_confirmed(client, auth):
    uid = _user()
    headers = auth(uid)
    profile = client.patch(
        "/api/fitness/profile",
        json={"primary_goal": "muscle_gain", "training_frequency_per_week": 2},
        headers=headers,
    )
    assert profile.status_code == 200

    generated = client.post(
        "/api/fitness/workout-plans/generate",
        json={"idempotency_key": "draft-1", "cycle_weeks": 2},
        headers=headers,
    )
    assert generated.status_code == 200
    data = generated.json()["data"]
    assert data["needs_confirmation"] is True
    assert data["status"] == "draft"
    assert data["plan"]["goal_type"] == "muscle_gain"
    assert len(data["plan"]["training_days"]) == 2

    duplicate = client.post(
        "/api/fitness/workout-plans/generate",
        json={"idempotency_key": "draft-1", "cycle_weeks": 2},
        headers=headers,
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["data"]["plan"] == data["plan"]

    confirmed = client.post(
        "/api/fitness/workout-plans/confirm",
        json={"draft_key": "draft-1", "confirm": True, "idempotency_key": "confirmed-1"},
        headers=headers,
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["data"]["status"] == "confirmed"
    assert confirmed.json()["data"]["plan"]["status"] == "active"


def test_plan_draft_can_be_rejected_and_plan_can_be_revoked(client, auth):
    uid = _user()
    headers = auth(uid)
    generated = client.post(
        "/api/fitness/workout-plans/generate",
        json={"idempotency_key": "draft-reject"},
        headers=headers,
    )
    assert generated.status_code == 200
    rejected = client.post(
        "/api/fitness/workout-plans/confirm",
        json={"draft_key": "draft-reject", "confirm": False},
        headers=headers,
    )
    assert rejected.status_code == 200
    assert rejected.json()["data"]["status"] == "rejected"

    exercise_id = _exercise_id(client, auth)
    created = client.post(
        "/api/fitness/workout-plans",
        json=_plan_payload(exercise_id, key="revoke-plan"),
        headers=headers,
    )
    plan_id = created.json()["data"]["plan"]["id"]
    missing_confirm = client.post(f"/api/fitness/workout-plans/{plan_id}/revoke", json={"confirm": False}, headers=headers)
    assert missing_confirm.status_code == 409
    revoked = client.post(f"/api/fitness/workout-plans/{plan_id}/revoke", json={"confirm": True}, headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["data"]["plan"]["status"] == "archived"

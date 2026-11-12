"""P0-1 contract tests for fitness profile, goals, and health constraints.

These tests intentionally describe the public fitness API before its production
implementation exists.  They use only the test auth token and isolated test
data configured by ``tests/conftest.py``.
"""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"fitness-{uuid4().hex[:12]}"


def _profile_payload() -> dict:
    return {
        "height_cm": 175,
        "weight_kg": 72.5,
        "training_experience": "beginner",
        "training_frequency_per_week": 3,
        "equipment": ["哑铃", "瑜伽垫"],
        "available_minutes": 45,
        "dietary_preferences": ["家常菜"],
        "health_constraints": [
            {
                "kind": "allergy",
                "value": "花生",
                "severity": "high",
                "source": "user",
            },
            {
                "kind": "pain",
                "value": "左膝深蹲时疼痛",
                "severity": "medium",
                "source": "user",
            },
        ],
    }


def _goal_payload() -> dict:
    return {
        "goal_type": "fat_loss",
        "target_value": 66,
        "unit": "kg",
        "start_date": "2026-11-12",
        "end_date": "2027-02-12",
    }


def test_profile_can_be_created_and_read_with_health_constraints(client, auth):
    uid = _user()
    headers = auth(uid)

    response = client.patch(
        "/api/fitness/profile",
        json=_profile_payload(),
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["profile"]["height_cm"] == 175
    assert body["data"]["profile"]["weight_kg"] == 72.5
    assert body["data"]["profile"]["equipment"] == ["哑铃", "瑜伽垫"]
    assert body["data"]["profile"]["dietary_preferences"] == ["家常菜"]
    assert body["data"]["profile"]["health_constraints"][0]["value"] == "花生"

    read = client.get("/api/fitness/profile", headers=headers)
    assert read.status_code == 200
    assert read.json()["data"]["profile"] == body["data"]["profile"]


def test_profile_patch_replaces_only_supplied_fields(client, auth):
    uid = _user()
    headers = auth(uid)
    client.patch("/api/fitness/profile", json=_profile_payload(), headers=headers)

    response = client.patch(
        "/api/fitness/profile",
        json={"weight_kg": 70.0, "available_minutes": 30},
        headers=headers,
    )

    assert response.status_code == 200
    profile = response.json()["data"]["profile"]
    assert profile["weight_kg"] == 70.0
    assert profile["available_minutes"] == 30
    assert profile["height_cm"] == 175
    assert profile["health_constraints"][0]["value"] == "花生"


def test_profile_rejects_invalid_measurements_and_constraint_shape(client, auth):
    uid = _user()
    headers = auth(uid)

    invalid_measurements = client.patch(
        "/api/fitness/profile",
        json={"height_cm": 20, "weight_kg": 0, "training_frequency_per_week": 8},
        headers=headers,
    )
    assert invalid_measurements.status_code == 422

    invalid_types = client.patch(
        "/api/fitness/profile",
        json={"gender": 7, "equipment": "哑铃"},
        headers=headers,
    )
    assert invalid_types.status_code == 422

    invalid_goal = client.post(
        "/api/fitness/goals",
        json={"goal_type": "fat_loss", "target_value": "NaN"},
        headers=headers,
    )
    assert invalid_goal.status_code == 422

    invalid_goal_type = client.post(
        "/api/fitness/goals",
        json={"goal_type": "fat_loss", "target_value": "66"},
        headers=headers,
    )
    assert invalid_goal_type.status_code == 422

    invalid_goal_bool = client.post(
        "/api/fitness/goals",
        json={"goal_type": "fat_loss", "target_value": True},
        headers=headers,
    )
    assert invalid_goal_bool.status_code == 422

    invalid_huge_number = client.patch(
        "/api/fitness/profile",
        json={"height_cm": 10**1000},
        headers=headers,
    )
    assert invalid_huge_number.status_code == 422

    invalid_null = client.patch(
        "/api/fitness/profile",
        json={"timezone": None, "source": None},
        headers=headers,
    )
    assert invalid_null.status_code == 422

    invalid_constraint = client.patch(
        "/api/fitness/profile",
        json={"health_constraints": [{"kind": "unknown", "value": "x"}]},
        headers=headers,
    )
    assert invalid_constraint.status_code == 422


def test_profile_and_goals_are_isolated_by_authenticated_user(client, auth):
    owner = _user()
    other = _user()
    owner_headers = auth(owner)
    other_headers = auth(other)

    client.patch("/api/fitness/profile", json=_profile_payload(), headers=owner_headers)
    created = client.post("/api/fitness/goals", json=_goal_payload(), headers=owner_headers)
    assert created.status_code == 201

    other_profile = client.get("/api/fitness/profile", headers=other_headers)
    other_goals = client.get("/api/fitness/goals", headers=other_headers)
    assert other_profile.status_code == 200
    assert other_profile.json()["data"]["profile"] == {}
    assert other_goals.status_code == 200
    assert other_goals.json()["data"]["goals"] == []


def test_goal_crud_is_confirmable_and_auditable(client, auth):
    uid = _user()
    headers = auth(uid)

    created = client.post("/api/fitness/goals", json=_goal_payload(), headers=headers)
    assert created.status_code == 201
    goal = created.json()["data"]["goal"]
    goal_id = goal["id"]
    assert goal["status"] == "active"
    assert "created_at" in goal and "updated_at" in goal
    assert "user_id" not in goal

    updated = client.patch(
        f"/api/fitness/goals/{goal_id}",
        json={"target_value": 65, "status": "paused"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["goal"]["target_value"] == 65
    assert updated.json()["data"]["goal"]["status"] == "paused"

    invalid_null = client.patch(
        f"/api/fitness/goals/{goal_id}",
        json={"goal_type": None, "status": None, "source": None},
        headers=headers,
    )
    assert invalid_null.status_code == 422

    deleted = client.request(
        "DELETE",
        f"/api/fitness/goals/{goal_id}",
        json={"confirm": True},
        headers=headers,
    )
    assert deleted.status_code == 200
    assert client.get("/api/fitness/goals", headers=headers).json()["data"]["goals"] == []


def test_profile_forget_requires_explicit_confirmation(client, auth):
    uid = _user()
    headers = auth(uid)
    client.patch("/api/fitness/profile", json=_profile_payload(), headers=headers)
    client.post("/api/fitness/goals", json=_goal_payload(), headers=headers)

    rejected = client.post(
        "/api/fitness/profile/forget",
        json={"confirm": False},
        headers=headers,
    )
    assert rejected.status_code in (400, 409)
    assert client.get("/api/fitness/profile", headers=headers).json()["data"]["profile"]

    forgotten = client.post(
        "/api/fitness/profile/forget",
        json={"confirm": True},
        headers=headers,
    )
    assert forgotten.status_code == 200
    assert forgotten.json()["status"] == "fitness_profile_forgotten"
    assert client.get("/api/fitness/profile", headers=headers).json()["data"]["profile"] == {}
    assert client.get("/api/fitness/goals", headers=headers).json()["data"]["goals"] == []


def test_health_constraint_crud_is_user_scoped(client, auth):
    owner = _user()
    other = _user()
    owner_headers = auth(owner)
    other_headers = auth(other)

    created = client.post(
        "/api/fitness/constraints",
        json={"kind": "allergy", "value": "虾", "severity": "high"},
        headers=owner_headers,
    )
    assert created.status_code == 201
    constraint = created.json()["data"]["health_constraint"]
    constraint_id = constraint["id"]

    assert client.get("/api/fitness/constraints", headers=other_headers).json()["data"]["health_constraints"] == []
    assert client.patch(
        f"/api/fitness/constraints/{constraint_id}",
        json={"value": "甲壳类", "active": False},
        headers=other_headers,
    ).status_code == 404

    updated = client.patch(
        f"/api/fitness/constraints/{constraint_id}",
        json={"value": "甲壳类", "active": False},
        headers=owner_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["health_constraint"]["value"] == "甲壳类"

    invalid_null = client.patch(
        f"/api/fitness/constraints/{constraint_id}",
        json={"kind": None, "value": None, "active": None, "source": None},
        headers=owner_headers,
    )
    assert invalid_null.status_code == 422

    deleted = client.request(
        "DELETE",
        f"/api/fitness/constraints/{constraint_id}",
        json={"confirm": True},
        headers=owner_headers,
    )
    assert deleted.status_code == 200
    assert client.get("/api/fitness/constraints", headers=owner_headers).json()["data"]["health_constraints"] == []


def test_profile_delete_requires_confirmation(client, auth):
    uid = _user()
    headers = auth(uid)
    client.patch("/api/fitness/profile", json={"height_cm": 175}, headers=headers)

    rejected = client.request("DELETE", "/api/fitness/profile", json={"confirm": False}, headers=headers)
    assert rejected.status_code == 409

    deleted = client.request("DELETE", "/api/fitness/profile", json={"confirm": True}, headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "fitness_profile_deleted"
    assert client.get("/api/fitness/profile", headers=headers).json()["data"]["profile"] == {}

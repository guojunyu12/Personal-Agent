"""P0-2 contract tests for the shared exercise library."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"workout-{uuid4().hex[:12]}"


def test_exercises_list_is_shared_and_contains_required_fields(client, auth):
    first = client.get("/api/fitness/exercises", headers=auth(_user()))
    second = client.get("/api/fitness/exercises", headers=auth(_user()))

    assert first.status_code == 200
    assert second.status_code == 200
    exercises = first.json()["data"]["exercises"]
    assert exercises
    assert exercises == second.json()["data"]["exercises"]
    required = {"id", "name", "category", "target_muscles", "equipment", "difficulty", "cautions", "steps"}
    assert required <= exercises[0].keys()
    assert all(exercise["target_muscles"] for exercise in exercises)
    assert all(exercise["equipment"] for exercise in exercises)
    assert all(exercise["steps"] for exercise in exercises)


def test_exercises_can_be_filtered_by_category_muscle_equipment_and_difficulty(client, auth):
    headers = auth(_user())

    response = client.get(
        "/api/fitness/exercises",
        params={
            "category": "strength",
            "target_muscles": "chest",
            "equipment": "bodyweight",
            "difficulty": "beginner",
        },
        headers=headers,
    )

    assert response.status_code == 200
    exercises = response.json()["data"]["exercises"]
    assert exercises
    assert all(item["category"] == "strength" for item in exercises)
    assert all("chest" in item["target_muscles"] for item in exercises)
    assert all("bodyweight" in item["equipment"] for item in exercises)
    assert all(item["difficulty"] == "beginner" for item in exercises)


def test_exercise_detail_returns_steps_and_safety_guidance(client, auth):
    headers = auth(_user())
    listed = client.get("/api/fitness/exercises", headers=headers).json()["data"]["exercises"]
    exercise_id = listed[0]["id"]

    response = client.get(f"/api/fitness/exercises/{exercise_id}", headers=headers)

    assert response.status_code == 200
    exercise = response.json()["data"]["exercise"]
    assert exercise["id"] == exercise_id
    assert isinstance(exercise["steps"], list) and exercise["steps"]
    assert isinstance(exercise["cautions"], list) and exercise["cautions"]


def test_missing_exercise_returns_not_found(client, auth):
    response = client.get("/api/fitness/exercises/999999", headers=auth(_user()))

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"

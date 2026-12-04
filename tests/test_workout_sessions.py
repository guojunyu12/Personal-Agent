"""P0-2 contract tests for workout sessions and check-ins."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"session-{uuid4().hex[:12]}"


def _plan(client, headers, auth, key="session-plan"):
    exercise = client.get("/api/fitness/exercises", headers=auth(_user())).json()["data"]["exercises"][0]
    payload = {
        "title": "会话测试计划",
        "goal_type": "fitness",
        "cycle_weeks": 1,
        "status": "active",
        "idempotency_key": key,
        "training_days": [{
            "week_number": 1,
            "day_number": 1,
            "title": "测试训练日",
            "prescriptions": [{"exercise_id": exercise["id"], "sets": 2, "reps": 10, "rest_seconds": 60}],
        }],
    }
    created = client.post("/api/fitness/workout-plans", json=payload, headers=headers)
    assert created.status_code == 201
    plan = created.json()["data"]["plan"]
    prescription = plan["training_days"][0]["prescriptions"][0]
    return plan, prescription, exercise


def test_session_start_log_finish_and_history(client, auth):
    uid = _user()
    headers = auth(uid)
    plan, prescription, exercise = _plan(client, headers, auth)

    started = client.post(
        "/api/fitness/workout-sessions",
        json={
            "plan_id": plan["id"],
            "training_day_id": plan["training_days"][0]["id"],
            "started_at": "2026-11-13T08:00:00+08:00",
            "idempotency_key": "start-1",
        },
        headers=headers,
    )
    assert started.status_code == 201
    session = started.json()["data"]["session"]
    session_id = session["id"]

    duplicate = client.post(
        "/api/fitness/workout-sessions",
        json={"plan_id": plan["id"], "training_day_id": plan["training_days"][0]["id"], "idempotency_key": "start-1"},
        headers=headers,
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["data"]["session"]["id"] == session_id

    logged = client.post(
        f"/api/fitness/workout-sessions/{session_id}/sets",
        json={
            "prescription_id": prescription["id"],
            "exercise_id": exercise["id"],
            "set_number": 1,
            "completed": True,
            "reps": 10,
            "weight_kg": 12.5,
            "rpe": 7,
            "idempotency_key": "set-1",
        },
        headers=headers,
    )
    assert logged.status_code == 201
    assert logged.json()["data"]["set"]["reps"] == 10

    duplicate_set = client.post(
        f"/api/fitness/workout-sessions/{session_id}/sets",
        json={"prescription_id": prescription["id"], "exercise_id": exercise["id"], "set_number": 1, "completed": True, "reps": 10, "idempotency_key": "set-1"},
        headers=headers,
    )
    assert duplicate_set.status_code == 200
    assert duplicate_set.json()["data"]["set"]["id"] == logged.json()["data"]["set"]["id"]

    finished = client.post(
        f"/api/fitness/workout-sessions/{session_id}/finish",
        json={"duration_seconds": 1800, "fatigue_rpe": 8, "notes": "状态良好", "ended_at": "2026-11-13T08:30:00+08:00"},
        headers=headers,
    )
    assert finished.status_code == 200
    completed = finished.json()["data"]["session"]
    assert completed["status"] == "completed"
    assert completed["duration_seconds"] == 1800
    assert completed["fatigue_rpe"] == 8
    assert 0 < completed["completion_rate"] < 1

    after_finish = client.post(
        f"/api/fitness/workout-sessions/{session_id}/sets",
        json={"exercise_id": exercise["id"], "set_number": 2, "completed": True, "reps": 10, "idempotency_key": "set-2"},
        headers=headers,
    )
    assert after_finish.status_code == 409

    history = client.get(
        "/api/fitness/workout-sessions",
        params={"date_from": "2026-11-13", "date_to": "2026-11-13"},
        headers=headers,
    )
    assert history.status_code == 200
    assert [item["id"] for item in history.json()["data"]["sessions"]] == [session_id]


def test_session_state_and_user_isolation(client, auth):
    owner = _user()
    other = _user()
    owner_headers = auth(owner)
    other_headers = auth(other)
    plan, prescription, exercise = _plan(client, owner_headers, auth, key="scope-plan")

    started = client.post(
        "/api/fitness/workout-sessions",
        json={"plan_id": plan["id"], "training_day_id": plan["training_days"][0]["id"], "idempotency_key": "scope-start"},
        headers=owner_headers,
    )
    session_id = started.json()["data"]["session"]["id"]
    assert client.get(f"/api/fitness/workout-sessions/{session_id}", headers=other_headers).status_code == 404
    assert client.post(
        "/api/fitness/workout-sessions",
        json={"idempotency_key": "scope-start-2"},
        headers=owner_headers,
    ).status_code == 409
    assert client.post(
        f"/api/fitness/workout-sessions/{session_id}/sets",
        json={"prescription_id": prescription["id"], "exercise_id": exercise["id"], "set_number": 1, "completed": True, "reps": 10, "idempotency_key": "foreign-set"},
        headers=other_headers,
    ).status_code == 404


def test_session_rejects_invalid_inputs(client, auth):
    uid = _user()
    headers = auth(uid)
    plan, _, exercise = _plan(client, headers, auth, key="invalid-plan")
    started = client.post("/api/fitness/workout-sessions", json={"plan_id": plan["id"], "idempotency_key": "invalid-start"}, headers=headers)
    session_id = started.json()["data"]["session"]["id"]

    missing_measurement = client.post(
        f"/api/fitness/workout-sessions/{session_id}/sets",
        json={"exercise_id": exercise["id"], "set_number": 1, "idempotency_key": "missing-measurement"},
        headers=headers,
    )
    assert missing_measurement.status_code == 422

    bad_dates = client.get(
        "/api/fitness/workout-sessions",
        params={"date_from": "2026-11-14", "date_to": "2026-11-13"},
        headers=headers,
    )
    assert bad_dates.status_code == 422


def test_profile_forget_removes_workout_records(client, auth):
    uid = _user()
    headers = auth(uid)
    plan, _, _ = _plan(client, headers, auth, key="forget-plan")
    started = client.post(
        "/api/fitness/workout-sessions",
        json={"plan_id": plan["id"], "training_day_id": plan["training_days"][0]["id"], "idempotency_key": "forget-session"},
        headers=headers,
    )
    session_id = started.json()["data"]["session"]["id"]

    forgotten = client.post("/api/fitness/profile/forget", json={"confirm": True}, headers=headers)
    assert forgotten.status_code == 200
    assert client.get(f"/api/fitness/workout-plans/{plan['id']}", headers=headers).status_code == 404
    assert client.get(f"/api/fitness/workout-sessions/{session_id}", headers=headers).status_code == 404


def test_session_rejects_cross_day_and_excess_prescription_sets(client, auth):
    uid = _user()
    headers = auth(uid)
    plan, prescription, exercise = _plan(client, headers, auth, key="integrity-plan")
    second = client.patch(
        f"/api/fitness/workout-plans/{plan['id']}",
        json={"training_days": [{"week_number": 1, "day_number": 2, "title": "新训练日", "prescriptions": [{"exercise_id": exercise["id"], "sets": 1, "reps": 5}]}]},
        headers=headers,
    )
    assert second.status_code == 200
    current_day = second.json()["data"]["plan"]["training_days"][0]
    started = client.post(
        "/api/fitness/workout-sessions",
        json={"plan_id": plan["id"], "training_day_id": current_day["id"], "idempotency_key": "integrity-session"},
        headers=headers,
    )
    session_id = started.json()["data"]["session"]["id"]
    foreign_day = client.post(
        f"/api/fitness/workout-sessions/{session_id}/sets",
        json={"prescription_id": prescription["id"], "exercise_id": exercise["id"], "set_number": 1, "reps": 8, "idempotency_key": "old-day"},
        headers=headers,
    )
    assert foreign_day.status_code == 409
    current_prescription = current_day["prescriptions"][0]
    too_many = client.post(
        f"/api/fitness/workout-sessions/{session_id}/sets",
        json={"prescription_id": current_prescription["id"], "exercise_id": exercise["id"], "set_number": 2, "reps": 5, "idempotency_key": "too-many"},
        headers=headers,
    )
    assert too_many.status_code == 409

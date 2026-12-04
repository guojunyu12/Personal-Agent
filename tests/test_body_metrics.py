"""P1-1 historical body measurement API contracts."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"body-{uuid4().hex[:12]}"


def test_body_metrics_are_user_scoped_and_idempotent(client, auth):
    owner, other = _user(), _user()
    owner_headers, other_headers = auth(owner), auth(other)
    payload = {
        "measurement_date": "2026-11-10",
        "weight_kg": 72.4,
        "body_fat_pct": 19.2,
        "waist_cm": 82.0,
        "circumferences": {"neck_cm": 38.0},
        "idempotency_key": "body-2026-11-10",
    }
    created = client.post("/api/fitness/body-metrics", json=payload, headers=owner_headers)
    assert created.status_code == 201
    metric = created.json()["data"]["metric"]
    assert metric["weight_kg"] == 72.4
    assert metric["circumferences"] == {"neck_cm": 38.0}
    assert "user_id" not in metric

    replay = client.post("/api/fitness/body-metrics", json=payload, headers=owner_headers)
    assert replay.status_code == 201
    assert replay.json()["data"]["idempotent_replay"] is True
    assert replay.json()["data"]["metric"]["id"] == metric["id"]

    owner_rows = client.get("/api/fitness/body-metrics", headers=owner_headers)
    assert owner_rows.status_code == 200
    assert len(owner_rows.json()["data"]["metrics"]) == 1
    assert client.get("/api/fitness/body-metrics", headers=other_headers).json()["data"]["metrics"] == []
    assert client.get(f"/api/fitness/body-metrics/{metric['id']}", headers=other_headers).status_code == 404


def test_body_metric_validation_and_date_filter(client, auth):
    uid = _user()
    headers = auth(uid)
    missing = client.post(
        "/api/fitness/body-metrics",
        json={"measurement_date": "2026-11-10", "idempotency_key": "missing"},
        headers=headers,
    )
    assert missing.status_code == 422
    bad = client.post(
        "/api/fitness/body-metrics",
        json={"measurement_date": "2026-11-11", "weight_kg": 70, "idempotency_key": "bad", "circumferences": {"waist": -1}},
        headers=headers,
    )
    assert bad.status_code == 422
    for day, weight, key in (("2026-11-10", 72, "m1"), ("2026-11-12", 71.5, "m2")):
        response = client.post(
            "/api/fitness/body-metrics",
            json={"measurement_date": day, "weight_kg": weight, "idempotency_key": key},
            headers=headers,
        )
        assert response.status_code == 201
    filtered = client.get(
        "/api/fitness/body-metrics?start_date=2026-11-11&end_date=2026-11-12",
        headers=headers,
    )
    assert [row["measurement_date"] for row in filtered.json()["data"]["metrics"]] == ["2026-11-12"]
    invalid_range = client.get(
        "/api/fitness/body-metrics?start_date=2026-11-13&end_date=2026-11-12",
        headers=headers,
    )
    assert invalid_range.status_code == 422


def test_profile_forget_removes_body_metric_history(client, auth):
    uid = _user()
    headers = auth(uid)
    assert client.post(
        "/api/fitness/body-metrics",
        json={"weight_kg": 70, "idempotency_key": "forget-body"},
        headers=headers,
    ).status_code == 201
    forgotten = client.post("/api/fitness/profile/forget", json={"confirm": True}, headers=headers)
    assert forgotten.status_code == 200
    assert client.get("/api/fitness/body-metrics", headers=headers).json()["data"]["metrics"] == []

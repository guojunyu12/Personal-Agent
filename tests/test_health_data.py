from __future__ import annotations

from uuid import uuid4


def _uid(prefix: str = "health") -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def test_manual_health_data_is_isolated_and_deduplicated(client, auth):
    owner, other = _uid(), _uid()
    headers = auth(owner)
    payload = {
        "provider": "manual",
        "device_id": "manual",
        "data_type": "weight_kg",
        "observed_at": "2026-11-10T08:00:00+08:00",
        "value": 72.4,
        "idempotency_key": "health-weight-1",
        "metadata": {"source": "form"},
    }
    created = client.post("/api/fitness/health-data", json=payload, headers=headers)
    assert created.status_code == 201, created.text
    record = created.json()["data"]["record"]
    assert record["unit"] == "kg"
    assert record["status"] == "active"
    assert "source_metadata_hash" in record["metadata"]
    replay = client.post("/api/fitness/health-data", json=payload, headers=headers)
    assert replay.status_code == 201
    assert replay.json()["data"]["idempotent_replay"] is True
    duplicate = dict(payload, idempotency_key="health-weight-2")
    duplicate_response = client.post("/api/fitness/health-data", json=duplicate, headers=headers)
    assert duplicate_response.json()["data"]["record"]["id"] == record["id"]
    assert client.get("/api/fitness/health-data", headers=auth(other)).json()["data"]["records"] == []
    assert client.get(f"/api/fitness/health-data/{record['id']}", headers=auth(other)).status_code == 404


def test_csv_import_failure_anomaly_revoke_and_delete(client, auth):
    uid = _uid()
    headers = auth(uid)
    csv_content = "data_type,observed_at,value,unit\nsteps,2026-11-10T00:00:00Z,12000,count\nheart_rate_bpm,2026-11-10T00:01:00Z,500,bpm\nunknown,not-a-date,1,unit\n"
    imported = client.post(
        "/api/fitness/health-data/import",
        json={"provider": "csv", "device_id": "mock-band", "format": "csv", "content": csv_content, "idempotency_key": "csv-1"},
        headers=headers,
    )
    assert imported.status_code == 201, imported.text
    assert imported.json()["data"]["created_count"] == 2
    assert imported.json()["data"]["failure_count"] == 1
    failures = client.get("/api/fitness/health-data/import-failures", headers=headers)
    assert failures.status_code == 200
    assert failures.json()["data"]["failures"][0]["error_message"].startswith("第")
    records = client.get("/api/fitness/health-data?data_type=heart_rate_bpm", headers=headers).json()["data"]["records"]
    assert records[0]["anomaly_flags"] == ["out_of_expected_range"]
    record_id = records[0]["id"]
    assert client.post(f"/api/fitness/health-data/{record_id}/revoke", json={"confirm": False}, headers=headers).status_code == 409
    revoked = client.post(f"/api/fitness/health-data/{record_id}/revoke", json={"confirm": True}, headers=headers)
    assert revoked.status_code == 200
    assert client.get("/api/fitness/health-data", headers=headers).json()["data"]["records"]
    assert client.get("/api/fitness/health-data", params={"include_revoked": True}, headers=headers).json()["data"]["records"][1]["status"] == "revoked"
    assert client.request("DELETE", f"/api/fitness/health-data/{record_id}", json={"confirm": True}, headers=headers).status_code == 200


def test_health_data_appears_in_weekly_review(client, auth):
    uid = _uid("review")
    headers = auth(uid)
    for day, value, key in (("2026-11-09T08:00:00Z", 75, "w1"), ("2026-11-15T08:00:00Z", 73, "w2"), ("2026-11-12T08:00:00Z", 8000, "s1")):
        data_type = "steps" if key == "s1" else "weight_kg"
        client.post("/api/fitness/health-data", json={"data_type": data_type, "observed_at": day, "value": value, "idempotency_key": key}, headers=headers)
    review = client.get("/api/fitness/weekly-review?start_date=2026-11-09&end_date=2026-11-15", headers=headers)
    assert review.status_code == 200, review.text
    data = review.json()["data"]["review"]
    assert data["health_data"]["training_load"]["steps"] == 8000
    assert data["body_metrics"]["current"]["weight_kg"] == 73
    assert data["body_metrics"]["change"]["weight_kg"] == -2

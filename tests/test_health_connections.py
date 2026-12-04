from __future__ import annotations

from uuid import uuid4


def _key(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def test_provider_status_and_csv_sync_are_idempotent_and_user_scoped(client, auth):
    owner, other = _key("device-owner"), _key("device-other")
    headers = auth(owner)
    status = client.get("/api/fitness/health-data/status", headers=headers)
    assert status.status_code == 200
    providers = {item["provider"]: item["status"] for item in status.json()["data"]["providers"]}
    assert providers["csv"] == "connected"
    assert providers["apple_health"] == "adapter_pending"

    body = {"provider": "csv", "device_id": "band-1", "display_name": "测试手环", "idempotency_key": _key("connection")}
    created = client.post("/api/fitness/health-data/connections", json=body, headers=headers)
    assert created.status_code == 201, created.text
    connection = created.json()["data"]["connection"]
    assert connection["status"] == "connected"
    replay = client.post("/api/fitness/health-data/connections", json=body, headers=headers)
    assert replay.status_code == 201
    assert replay.json()["data"]["idempotent_replay"] is True

    csv = "data_type,observed_at,value,unit\nsteps,2026-11-14T00:00:00Z,1000,count\n"
    sync_body = {"format": "csv", "content": csv, "idempotency_key": _key("sync")}
    synced = client.post(f"/api/fitness/health-data/connections/{connection['id']}/sync", json=sync_body, headers=headers)
    assert synced.status_code == 201, synced.text
    assert synced.json()["data"]["sync"]["status"] == "succeeded"
    duplicate = client.post(f"/api/fitness/health-data/connections/{connection['id']}/sync", json=sync_body, headers=headers)
    assert duplicate.json()["data"]["sync"]["id"] == synced.json()["data"]["sync"]["id"]
    assert len(client.get("/api/fitness/health-data", headers=headers).json()["data"]["records"]) == 1
    assert client.get("/api/fitness/health-data/connections", headers=auth(other)).json()["data"]["connections"] == []
    assert client.get(f"/api/fitness/health-data/connections/{connection['id']}/syncs", headers=auth(other)).status_code == 404
    assert client.post(f"/api/fitness/health-data/connections/{connection['id']}/revoke", json={"confirm": True}, headers=auth(other)).status_code == 404


def test_pending_adapter_and_revoked_connection_do_not_claim_sync(client, auth):
    uid = _key("pending")
    headers = auth(uid)
    pending = client.post(
        "/api/fitness/health-data/connections",
        json={"provider": "apple_health", "device_id": "apple-health", "idempotency_key": _key("apple")},
        headers=headers,
    )
    connection = pending.json()["data"]["connection"]
    assert connection["status"] == "adapter_pending"
    sync = client.post(
        f"/api/fitness/health-data/connections/{connection['id']}/sync",
        json={"format": "json", "content": "[]", "idempotency_key": _key("pending-sync")},
        headers=headers,
    )
    assert sync.json()["data"]["sync"]["status"] == "failed"
    assert sync.json()["data"]["sync"]["error"]["code"] == "adapter_pending"
    revoked = client.post(f"/api/fitness/health-data/connections/{connection['id']}/revoke", json={"confirm": True}, headers=headers)
    assert revoked.status_code == 200
    assert revoked.json()["data"]["connection"]["status"] == "revoked"
    retry = client.post(
        f"/api/fitness/health-data/connections/{connection['id']}/sync",
        json={"format": "json", "content": "[]", "idempotency_key": _key("revoked-sync")},
        headers=headers,
    )
    assert retry.json()["data"]["sync"]["error"]["code"] == "authorization_revoked"


def test_pending_adapter_import_is_rejected(client, auth):
    response = client.post(
        "/api/fitness/health-data/import",
        json={
            "provider": "apple_health",
            "device_id": "apple-health",
            "format": "json",
            "content": "[]",
            "idempotency_key": _key("pending-import"),
        },
        headers=auth(_key("pending-import-user")),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_health_import"

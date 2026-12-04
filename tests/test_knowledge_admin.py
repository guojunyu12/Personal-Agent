from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def knowledge_admin_client(monkeypatch):
    token = "knowledge-admin-token-1234567890"
    monkeypatch.setenv("HARNESS_ADMIN_TOKENS", f"knowledge:{token}:*")
    monkeypatch.delenv("HARNESS_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    with TestClient(app) as client:
        yield client, token


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _payload(**overrides):
    data = {
        "title": "运营训练安全提示",
        "source_name": "safety.md",
        "knowledge_base": "fitness",
        "source_type": "markdown",
        "content": "出现疼痛时应停止训练，并在需要时咨询专业人士。",
        "visibility": "public",
        "idempotency_key": f"admin-{uuid4().hex}",
    }
    data.update(overrides)
    return data


def test_admin_can_import_list_rebuild_and_check_public_knowledge(knowledge_admin_client):
    client, token = knowledge_admin_client
    headers = _headers(token)
    created = client.post("/api/admin/fitness-knowledge/documents", json=_payload(), headers=headers)
    assert created.status_code == 201, created.text
    doc = created.json()["data"]["document"]
    assert doc["visibility"] == "public"
    assert "content" not in doc

    listed = client.get("/api/admin/fitness-knowledge/documents", headers=headers)
    assert listed.status_code == 200
    assert any(item["id"] == doc["id"] for item in listed.json()["data"]["documents"])

    status = client.get("/api/admin/fitness-knowledge/index-status", headers=headers)
    assert status.status_code == 200
    assert status.json()["data"]["index"]["documents"] >= 1

    rebuilt = client.post(f"/api/admin/fitness-knowledge/documents/{doc['id']}/rebuild", headers=headers)
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["data"]["chunks"] >= 1


def test_admin_rejects_private_document_and_missing_document_is_not_found(knowledge_admin_client):
    client, token = knowledge_admin_client
    headers = _headers(token)
    private = client.post(
        "/api/admin/fitness-knowledge/documents",
        json=_payload(visibility="private"),
        headers=headers,
    )
    assert private.status_code == 422
    missing = client.post("/api/admin/fitness-knowledge/documents/999999/rebuild", headers=headers)
    assert missing.status_code == 404

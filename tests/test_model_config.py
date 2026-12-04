"""P0-4 model-provider configuration control-plane contracts."""

from __future__ import annotations

import json

import pytest
import httpx
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def admin_client(monkeypatch):
    token = "model-config-admin-token-1234567890"
    monkeypatch.setenv("HARNESS_ADMIN_TOKENS", f"ops:{token}:*")
    monkeypatch.delenv("HARNESS_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    with TestClient(app) as client:
        yield client, token


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _config_payload(**overrides) -> dict:
    payload = {
        "provider_name": "Local OpenAI Compatible",
        "base_url": "http://127.0.0.1:9999/v1",
        "model_name": "local-chat",
        "api_key_env": "LOCAL_PROVIDER_API_KEY",
        "embedding_model": "local-embedding",
        "vision_model": "local-vision",
        "timeout": 12.5,
        "capabilities": ["chat", "json", "embedding", "vision"],
        "notes": "仅用于离线联调",
    }
    payload.update(overrides)
    return payload


def _create(client: TestClient, token: str, **overrides) -> dict:
    response = client.post(
        "/api/admin/model-configs",
        headers=_headers(token),
        json=_config_payload(**overrides),
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["data"]["config"]


def test_operator_can_list_default_and_create_config_without_exposing_credentials(admin_client):
    client, token = admin_client
    listed = client.get("/api/admin/model-configs", headers=_headers(token))
    assert listed.status_code == 200
    configs = listed.json()["data"]["configs"]
    assert configs
    deepseek = next(item for item in configs if item["provider_name"].lower() == "deepseek")
    assert deepseek["is_default"] is True
    assert "api_key" not in deepseek
    assert "DEEPSEEK_API_KEY" in (deepseek.get("api_key_env") or "")

    created = _create(client, token)
    assert created["provider_name"] == "Local OpenAI Compatible"
    assert created["model_name"] == "local-chat"
    assert created["api_key_configured"] is False
    assert "LOCAL_PROVIDER_API_KEY" in (created.get("api_key_env") or "")
    assert "api_key" not in created
    assert "local-chat" in json.dumps(created, ensure_ascii=False)


def test_operator_can_edit_enable_disable_set_default_and_delete_config(admin_client):
    client, token = admin_client
    config = _create(client, token)
    config_id = config["id"]

    updated = client.patch(
        f"/api/admin/model-configs/{config_id}",
        headers=_headers(token),
        json={"model_name": "local-chat-v2", "timeout": 30, "capabilities": ["chat", "json"], "notes": "已更新"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["config"]["model_name"] == "local-chat-v2"

    disabled = client.post(f"/api/admin/model-configs/{config_id}/disable", headers=_headers(token))
    assert disabled.status_code == 200
    assert disabled.json()["data"]["config"]["enabled"] is False

    enabled = client.post(f"/api/admin/model-configs/{config_id}/enable", headers=_headers(token))
    assert enabled.status_code == 200
    assert enabled.json()["data"]["config"]["enabled"] is True

    defaulted = client.post(
        f"/api/admin/model-configs/{config_id}/set-default",
        headers=_headers(token),
        json={"role": "main"},
    )
    assert defaulted.status_code == 200
    assert defaulted.json()["data"]["config"]["is_default"] is True

    deleted = client.delete(f"/api/admin/model-configs/{config_id}", headers=_headers(token))
    assert deleted.status_code == 200
    assert client.get(f"/api/admin/model-configs/{config_id}", headers=_headers(token)).status_code == 404


def test_main_vision_and_embedding_defaults_are_independent(admin_client):
    client, token = admin_client
    main = _create(client, token, provider_name="Main", model_name="main-model", capabilities=["chat"])
    vision = _create(client, token, provider_name="Vision", model_name="vision-model", capabilities=["vision"])
    embedding = _create(client, token, provider_name="Embedding", model_name="embedding-model", capabilities=["embedding"])

    for config_id, role in ((main["id"], "main"), (vision["id"], "vision"), (embedding["id"], "embedding")):
        response = client.post(
            f"/api/admin/model-configs/{config_id}/set-default",
            headers=_headers(token),
            json={"role": role},
        )
        assert response.status_code == 200

    defaults = client.get("/api/admin/model-configs/defaults", headers=_headers(token))
    assert defaults.status_code == 200
    selected = defaults.json()["data"]["defaults"]
    assert selected["main"]["id"] == main["id"]
    assert selected["vision"]["id"] == vision["id"]
    assert selected["embedding"]["id"] == embedding["id"]


def test_connection_and_capability_checks_use_mock_without_revealing_key(admin_client):
    client, token = admin_client
    config = _create(client, token, api_key_env="UNSET_PROVIDER_API_KEY")

    connection = client.post(f"/api/admin/model-configs/{config['id']}/test-connection", headers=_headers(token))
    assert connection.status_code == 200
    connection_data = connection.json()["data"]
    assert connection_data["mode"] == "mock"
    assert connection_data.get("api_key_configured", connection_data.get("credential_configured")) is False
    assert "api_key" not in json.dumps(connection_data, ensure_ascii=False)

    capabilities = client.post(f"/api/admin/model-configs/{config['id']}/probe-capabilities", headers=_headers(token))
    assert capabilities.status_code == 200
    capability_data = capabilities.json()["data"]
    assert set(capability_data["capabilities"]) >= {"chat"}
    assert "api_key" not in json.dumps(capability_data, ensure_ascii=False)


def test_configured_default_overlays_gateway_routing(admin_client, monkeypatch):
    monkeypatch.setenv("OPENAI_TEST_PROVIDER_KEY", "test-only-placeholder")
    client, token = admin_client
    config = _create(
        client,
        token,
        provider_name="Configured Provider",
        model_name="configured-main",
        api_key_env="OPENAI_TEST_PROVIDER_KEY",
        default_roles=["main"],
    )

    from app.gateway.config import get_config

    gateway = get_config()
    model_id = f"admin-config-{config['id']}"
    assert gateway.tiers["fast"][0] == model_id
    assert gateway.models[model_id].model == "configured-main"
    assert gateway.models[model_id].has_key() is True


def test_regular_user_cannot_view_or_modify_model_credentials(admin_client, auth):
    client, token = admin_client
    config = _create(client, token)

    assert client.get("/api/admin/model-configs").status_code == 401
    assert client.get("/api/admin/model-configs", headers=auth("ordinary-user")).status_code == 401
    assert client.patch(
        f"/api/admin/model-configs/{config['id']}",
        headers=auth("ordinary-user"),
        json={"model_name": "attempted-change"},
    ).status_code == 401


class _ProbeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self.headers = {}
        self.text = json.dumps(payload or {})
        self._payload = payload or {}

    def json(self):
        return self._payload


class _ProbeClient:
    def __init__(self, responses):
        self.responses = iter(responses)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, *args, **kwargs):
        return next(self.responses)

    def post(self, *args, **kwargs):
        return next(self.responses)


class _ClosingProbeClient(_ProbeClient):
    def __init__(self, responses):
        super().__init__(responses)
        self.closed = False
        self.post_kwargs = None

    def __exit__(self, *args):
        self.closed = True
        return False

    def post(self, *args, **kwargs):
        if self.closed:
            raise RuntimeError("client closed before completion")
        self.post_kwargs = kwargs
        return next(self.responses)


class _FailingProbeClient:
    def __init__(self, error):
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, *args, **kwargs):
        raise self.error

    def post(self, *args, **kwargs):
        raise self.error


@pytest.mark.parametrize(
    ("status_code", "kind"),
    [(401, "auth_401"), (403, "auth_403"), (404, "model_not_found"), (429, "rate_limited"), (503, "server")],
)
def test_connection_diagnostics_are_classified_and_redacted(admin_client, monkeypatch, status_code, kind):
    client, token = admin_client
    config = _create(client, token, api_key_env="PROBE_PROVIDER_API_KEY")
    monkeypatch.setenv("PROBE_PROVIDER_API_KEY", "test-only-placeholder")
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: _ProbeClient([_ProbeResponse(status_code)]))
    response = client.get(f"/api/admin/model-configs/{config['id']}", headers=_headers(token))
    assert response.status_code == 200
    result = client.post(f"/api/admin/model-configs/{config['id']}/test-connection", headers=_headers(token))
    assert result.status_code == 200
    data = result.json()["data"]
    assert data["diagnostic"]["kind"] == kind
    assert data["provider_reachable"] is False
    assert data["real_call_succeeded"] is False
    assert "test-only-placeholder" not in json.dumps(data, ensure_ascii=False)


def test_real_call_status_is_separate_from_provider_reachability(admin_client, monkeypatch):
    client, token = admin_client
    config = _create(client, token, api_key_env="PROBE_PROVIDER_API_KEY")
    monkeypatch.setenv("PROBE_PROVIDER_API_KEY", "test-only-placeholder")
    responses = [_ProbeResponse(200, {"data": []}), _ProbeResponse(200, {"choices": [{"message": {"content": "连接测试成功"}}]})]
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: _ProbeClient(responses))
    reachable = client.post(f"/api/admin/model-configs/{config['id']}/test-connection", headers=_headers(token))
    assert reachable.status_code == 200
    assert reachable.json()["data"]["provider_reachable"] is True
    assert reachable.json()["data"]["real_call_succeeded"] is False

    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: _ProbeClient([_ProbeResponse(200, {"data": []}), _ProbeResponse(200, {"choices": [{"message": {"content": "连接测试成功"}}]})]))
    called = client.post(f"/api/admin/model-configs/{config['id']}/test-call", headers=_headers(token))
    assert called.status_code == 200
    assert called.json()["data"]["real_call_succeeded"] is True
    assert called.json()["data"]["diagnostic"]["kind"] == "ok"


def test_real_call_keeps_http_client_open_until_completion(admin_client, monkeypatch):
    client, token = admin_client
    config = _create(client, token, api_key_env="PROBE_PROVIDER_API_KEY")
    monkeypatch.setenv("PROBE_PROVIDER_API_KEY", "test-only-placeholder")
    probe_client = _ClosingProbeClient([
        _ProbeResponse(200, {"data": []}),
        _ProbeResponse(200, {"choices": [{"message": {"content": "连接测试成功"}}]}),
    ])
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: probe_client)
    result = client.post(f"/api/admin/model-configs/{config['id']}/test-call", headers=_headers(token))
    assert result.status_code == 200
    assert result.json()["data"]["real_call_succeeded"] is True
    assert probe_client.post_kwargs["json"]["max_tokens"] >= 64


def test_empty_model_response_is_not_reported_as_success(admin_client, monkeypatch):
    client, token = admin_client
    config = _create(client, token, api_key_env="PROBE_PROVIDER_API_KEY")
    monkeypatch.setenv("PROBE_PROVIDER_API_KEY", "test-only-placeholder")
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: _ProbeClient([_ProbeResponse(200, {"data": []}), _ProbeResponse(200, {"choices": []})]))
    result = client.post(f"/api/admin/model-configs/{config['id']}/test-call", headers=_headers(token))
    assert result.status_code == 200
    data = result.json()["data"]
    assert data["ok"] is False
    assert data["diagnostic"]["kind"] == "empty_response"


def test_coding_plan_can_skip_missing_models_endpoint_for_real_call(admin_client, monkeypatch):
    client, token = admin_client
    config = _create(
        client,
        token,
        base_url="https://ark.cn-beijing.volces.com/api/coding/v3",
        model_name="deepseek-v4.1-flash",
        api_key_env="CODING_PLAN_PROVIDER_KEY",
    )
    monkeypatch.setenv("CODING_PLAN_PROVIDER_KEY", "test-only-placeholder")
    responses = [
        _ProbeResponse(404, {"error": {"message": "models endpoint unavailable"}}),
        _ProbeResponse(200, {"choices": [{"message": {"content": "连接测试成功"}}]}),
    ]
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: _ProbeClient(responses))

    reachable = client.post(f"/api/admin/model-configs/{config['id']}/test-connection", headers=_headers(token))
    assert reachable.status_code == 200
    reachable_data = reachable.json()["data"]
    assert reachable_data["provider_reachable"] is True
    assert reachable_data["real_call_succeeded"] is False
    assert reachable_data["diagnostic"]["kind"] == "provider_reachable"

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda *args, **kwargs: _ProbeClient([
            _ProbeResponse(404, {"error": {"message": "models endpoint unavailable"}}),
            _ProbeResponse(200, {"choices": [{"message": {"content": "连接测试成功"}}]}),
        ]),
    )
    called = client.post(f"/api/admin/model-configs/{config['id']}/test-call", headers=_headers(token))
    assert called.status_code == 200
    assert called.json()["data"]["real_call_succeeded"] is True


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (httpx.ConnectError("getaddrinfo failed"), "dns"),
        (httpx.ConnectError("TLS certificate verify failed"), "tls"),
        (httpx.ReadTimeout("upstream timed out"), "timeout"),
    ],
)
def test_network_diagnostics_are_classified_without_exception_details(admin_client, monkeypatch, exc, kind):
    client, token = admin_client
    config = _create(client, token, api_key_env="PROBE_PROVIDER_API_KEY")
    monkeypatch.setenv("PROBE_PROVIDER_API_KEY", "test-only-placeholder")
    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: _FailingProbeClient(exc))
    result = client.post(f"/api/admin/model-configs/{config['id']}/test-connection", headers=_headers(token))
    assert result.status_code == 200
    data = result.json()["data"]
    assert data["diagnostic"]["kind"] == kind
    assert "test-only-placeholder" not in json.dumps(data, ensure_ascii=False)


def test_unexpected_probe_failure_is_safe_and_does_not_return_500(admin_client, monkeypatch):
    client, token = admin_client
    config = _create(client, token, api_key_env="PROBE_PROVIDER_API_KEY")
    monkeypatch.setenv("PROBE_PROVIDER_API_KEY", "test-only-placeholder")

    class BrokenClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, *args, **kwargs):
            raise RuntimeError("provider SDK included sensitive body")

        def post(self, *args, **kwargs):
            raise RuntimeError("provider SDK included sensitive body")

    monkeypatch.setattr(httpx, "Client", lambda *args, **kwargs: BrokenClient())
    result = client.post(f"/api/admin/model-configs/{config['id']}/test-call", headers=_headers(token))
    assert result.status_code == 200
    data = result.json()["data"]
    assert data["ok"] is False
    assert data["diagnostic"]["kind"] == "internal"
    assert "provider SDK" not in json.dumps(data, ensure_ascii=False)


def test_model_config_changes_are_audited_without_raw_key(admin_client):
    client, token = admin_client
    config = _create(client, token)
    client.patch(
        f"/api/admin/model-configs/{config['id']}",
        headers=_headers(token),
        json={"notes": "审计测试"},
    )
    audit = client.get("/api/admin/changes", headers=_headers(token))
    assert audit.status_code == 200
    body = json.dumps(audit.json(), ensure_ascii=False)
    assert "model_config" in body or "model-provider" in body or "model_provider_config" in body
    assert "LOCAL_PROVIDER_API_KEY" not in body
    assert "api_key" not in body.lower() or "api_key_env" in body.lower()

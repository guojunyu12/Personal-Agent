"""Operator-managed provider and model configuration.

The store contains references to credentials only. The plaintext value is
resolved from an environment variable for a connection test and is never
persisted or returned.
"""

from __future__ import annotations

import json
import os
import re
import socket
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator
from sqlalchemy import select

from app import db
from app.admin.models import ModelProviderConfig
from app.admin.store import change, session
from app.agent.harness.admin import AdminPrincipal

ROLES = ("main", "vision", "embedding")
DEFAULT_PROVIDER = {
    "provider_name": "DeepSeek",
    "base_url": "https://api.deepseek.com/v1",
    "model_name": "deepseek-chat",
    "api_key_env": "DEEPSEEK_API_KEY",
    "credential_ref": "",
    "embedding_model": "",
    "vision_model": "",
    "timeout_seconds": 60.0,
    "capabilities": ["chat", "json"],
    "default_roles": ["main"],
    "notes": "系统预置的 OpenAI-compatible 配置",
}

# In-process, metadata-only probe state. It is deliberately bounded and never
# stores request bodies, response bodies, or credential values.
_PROBE_STATUS: dict[int, dict[str, Any]] = {}


def _diagnostic(kind: str, *, status_code: int | None = None, detail: str = "", retryable: bool = False) -> dict[str, Any]:
    messages = {
        "no_key": "未配置凭证，使用 mock 连接测试",
        "dns": "无法解析供应商地址，请检查 Base URL 或 DNS",
        "tls": "供应商 TLS/证书连接失败，请检查 HTTPS 配置",
        "timeout": "供应商连接超时，请检查网络或延长超时设置",
        "auth_401": "API Key 无效或未被供应商接受",
        "auth_403": "供应商拒绝访问，请检查权限或账户状态",
        "rate_limited": "供应商触发限流，请稍后重试",
        "server": "供应商服务暂时异常，请稍后重试",
        "model_not_found": "模型不存在或当前账号无权使用该模型",
        "empty_response": "供应商返回空响应，暂未判定为真实调用成功",
        "connect": "无法连接供应商，请检查网络和 Base URL",
        "provider_reachable": "Coding Plan 地址可达，模型列表接口未提供；请以真实调用测试为准",
        "internal": "模型连接测试暂时失败，已保留 mock 回退，请稍后重试",
        "ok": "真实模型调用成功",
    }
    return {
        "kind": kind,
        "message": messages.get(kind, "供应商调用失败，请稍后重试"),
        "status_code": status_code,
        "retryable": bool(retryable),
        "detail": (detail or "")[:160] if kind not in {"auth_401", "auth_403"} else "",
    }


def _remember_probe(config_id: int, result: dict[str, Any]) -> None:
    diagnostic = dict(result.get("diagnostic") or {})
    result.setdefault("ok", bool(result.get("real_call_success") or result.get("provider_reachable") or diagnostic.get("kind") == "no_key"))
    result["diagnostic_message"] = diagnostic.get("message") or result.get("message") or ""
    result["real_call_succeeded"] = bool(result.get("real_call_success"))
    _PROBE_STATUS[config_id] = {
        "configuration_saved": True,
        "credential_configured": bool(result.get("credential_configured")),
        "provider_reachable": result.get("provider_reachable"),
        "real_call_success": bool(result.get("real_call_success")),
        # ``/test-connection`` intentionally does not invoke a model. Keep
        # this separate from ``real_call_success=False`` so the UI can render
        # “尚未测试” instead of implying a failed real call.
        "real_call_checked": bool(result.get("real_call_checked")),
        "mode": result.get("mode", "mock"),
        "last_error": None if diagnostic.get("kind") in {"ok", "no_key"} else {
            "kind": diagnostic.get("kind"),
            "message": diagnostic.get("message"),
            "status_code": diagnostic.get("status_code"),
        },
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


def _runtime_status(config_id: int, *, credential_configured: bool = False) -> dict[str, Any]:
    current = dict(_PROBE_STATUS.get(config_id) or {})
    current.setdefault("configuration_saved", True)
    current.setdefault("credential_configured", credential_configured)
    current.setdefault("provider_reachable", None)
    current.setdefault("real_call_success", False)
    current.setdefault("real_call_checked", False)
    current.setdefault("mode", "mock")
    current.setdefault("last_error", None)
    return current


def _classify_exception(exc: Exception) -> dict[str, Any]:
    text = " ".join(str(part) for part in (exc, exc.__cause__, exc.__context__) if part)[:320].lower()
    if isinstance(exc, httpx.TimeoutException):
        return _diagnostic("timeout", detail=type(exc).__name__, retryable=True)
    if isinstance(exc, httpx.ConnectError):
        if any(token in text for token in ("getaddrinfo", "name or service", "nodename", "temporary failure in name")):
            return _diagnostic("dns", detail=type(exc).__name__, retryable=True)
        if any(token in text for token in ("ssl", "certificate", "tls")):
            return _diagnostic("tls", detail=type(exc).__name__)
        return _diagnostic("connect", detail=type(exc).__name__, retryable=True)
    if isinstance(exc, (socket.gaierror,)):  # defensive for custom transports
        return _diagnostic("dns", detail=type(exc).__name__, retryable=True)
    if isinstance(exc, httpx.TransportError):
        return _diagnostic("tls" if any(token in text for token in ("ssl", "certificate", "tls")) else "connect", detail=type(exc).__name__, retryable=True)
    return _diagnostic("connect", detail=type(exc).__name__, retryable=True)


def _classify_response(response: httpx.Response) -> dict[str, Any]:
    status_code = response.status_code
    if status_code == 401:
        return _diagnostic("auth_401", status_code=status_code)
    if status_code == 403:
        return _diagnostic("auth_403", status_code=status_code)
    if status_code == 404:
        return _diagnostic("model_not_found", status_code=status_code)
    if status_code == 429:
        return _diagnostic("rate_limited", status_code=status_code, retryable=True)
    if status_code >= 500:
        return _diagnostic("server", status_code=status_code, retryable=True)
    if status_code < 200 or status_code >= 300:
        return _diagnostic("connect", status_code=status_code)
    return _diagnostic("ok", status_code=status_code)


class ModelConfigCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_name: str = Field(min_length=1, max_length=128)
    base_url: str = Field(min_length=1, max_length=512)
    model_name: str = Field(min_length=1, max_length=256)
    api_key_env: str = Field(default="", max_length=128)
    credential_ref: str = Field(default="", max_length=256)
    embedding_model: str = Field(default="", max_length=256)
    vision_model: str = Field(default="", max_length=256)
    timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    timeout: float | None = Field(default=None, gt=0, le=600)
    capabilities: list[str] = Field(default_factory=list, max_length=30)
    default_roles: list[str] = Field(default_factory=list, max_length=3)
    notes: str = Field(default="", max_length=2000)
    enabled: StrictBool = True

    @model_validator(mode="before")
    @classmethod
    def accept_timeout_alias(cls, values):
        if isinstance(values, dict) and "timeout_seconds" not in values and "timeout" in values:
            values = dict(values)
            values["timeout_seconds"] = values.pop("timeout")
        return values

    @model_validator(mode="after")
    def normalize_timeout(self):
        if self.timeout is not None:
            self.timeout_seconds = self.timeout
        return self

    @field_validator("provider_name", "base_url", "model_name", "api_key_env", "credential_ref", "embedding_model", "vision_model", "notes", mode="before")
    @classmethod
    def clean_text(cls, value):
        if value is None:
            return ""
        return str(value).strip()

    @field_validator("api_key_env")
    @classmethod
    def validate_env_name(cls, value: str) -> str:
        if value and not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", value):
            raise ValueError("api_key_env 必须是环境变量名")
        return value

    @field_validator("capabilities", mode="before")
    @classmethod
    def clean_capabilities(cls, value):
        if value is None:
            return []
        if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
            raise ValueError("capabilities 必须是字符串列表")
        return list(dict.fromkeys(item.strip().lower() for item in value))

    @field_validator("default_roles", mode="before")
    @classmethod
    def clean_roles(cls, value):
        if value is None:
            return []
        if not isinstance(value, list) or any(item not in ROLES for item in value):
            raise ValueError("default_roles 只能包含 main、vision、embedding")
        return list(dict.fromkeys(value))


class ModelConfigPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_name: str | None = Field(default=None, min_length=1, max_length=128)
    base_url: str | None = Field(default=None, min_length=1, max_length=512)
    model_name: str | None = Field(default=None, min_length=1, max_length=256)
    api_key_env: str | None = Field(default=None, max_length=128)
    credential_ref: str | None = Field(default=None, max_length=256)
    embedding_model: str | None = Field(default=None, max_length=256)
    vision_model: str | None = Field(default=None, max_length=256)
    timeout_seconds: float | None = Field(default=None, gt=0, le=600)
    timeout: float | None = Field(default=None, gt=0, le=600)
    capabilities: list[str] | None = Field(default=None, max_length=30)
    default_roles: list[str] | None = Field(default=None, max_length=3)
    notes: str | None = Field(default=None, max_length=2000)
    enabled: StrictBool | None = None

    @model_validator(mode="before")
    @classmethod
    def accept_timeout_alias(cls, values):
        if isinstance(values, dict) and "timeout_seconds" not in values and "timeout" in values:
            values = dict(values)
            values["timeout_seconds"] = values.pop("timeout")
        return values

    @model_validator(mode="after")
    def normalize_timeout(self):
        if self.timeout is not None:
            self.timeout_seconds = self.timeout
        return self

    @field_validator("api_key_env")
    @classmethod
    def validate_env_name(cls, value: str | None) -> str | None:
        if value and not re.fullmatch(r"[A-Z][A-Z0-9_]{1,127}", value):
            raise ValueError("api_key_env 必须是环境变量名")
        return value


class DefaultRoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str) -> str:
        if value not in ROLES:
            raise ValueError("role 只能是 main、vision、embedding")
        return value


def _json(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _credential_status(row: ModelProviderConfig) -> dict[str, Any]:
    configured = bool(row.credential_ref)
    if row.api_key_env:
        value = (os.getenv(row.api_key_env) or "").strip()
        configured = configured or bool(value)
    masked = ""
    if row.api_key_env and (os.getenv(row.api_key_env) or "").strip():
        value = os.getenv(row.api_key_env, "").strip()
        masked = "••••" + value[-4:] if len(value) >= 4 else "••••"
    elif row.credential_ref:
        masked = "引用已配置"
    return {"configured": configured, "masked": masked}


def _serialize(row: ModelProviderConfig) -> dict[str, Any]:
    credential = _credential_status(row)
    return {
        "id": row.id,
        "provider_name": row.provider_name,
        "base_url": row.base_url,
        "model_name": row.model_name,
        "api_key_env": row.api_key_env,
        "credential_ref": row.credential_ref,
        "credential": credential,
        "api_key_configured": credential["configured"],
        "embedding_model": row.embedding_model,
        "vision_model": row.vision_model,
        "timeout_seconds": row.timeout_seconds,
        "timeout": row.timeout_seconds,
        "capabilities": _json(row.capabilities_json),
        "default_roles": _json(row.default_roles_json),
        "is_default": bool(_json(row.default_roles_json)),
        "notes": row.notes,
        "enabled": row.enabled,
        "source": row.source,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "status": _runtime_status(row.id, credential_configured=credential["configured"]),
    }


def _safe_snapshot(row: ModelProviderConfig) -> dict[str, Any]:
    value = _serialize(row)
    value.pop("credential", None)
    value.pop("api_key_env", None)
    value.pop("credential_ref", None)
    value["credential_configured"] = _credential_status(row)["configured"]
    return value


def ensure_default() -> None:
    db.init_db()
    with session(write=True) as store:
        row = store.scalar(select(ModelProviderConfig).order_by(ModelProviderConfig.id).limit(1))
        if row is not None:
            return
        row = ModelProviderConfig(
            **{key: value for key, value in DEFAULT_PROVIDER.items() if key not in {"capabilities", "default_roles"}},
            capabilities_json=json.dumps(DEFAULT_PROVIDER["capabilities"]),
            default_roles_json=json.dumps(DEFAULT_PROVIDER["default_roles"]),
            source="preset",
            created_by="system",
        )
        store.add(row)


def list_configs(*, include_disabled: bool = True) -> list[dict[str, Any]]:
    ensure_default()
    with session() as store:
        query = select(ModelProviderConfig).order_by(ModelProviderConfig.id)
        if not include_disabled:
            query = query.where(ModelProviderConfig.enabled.is_(True))
        return [_serialize(row) for row in store.scalars(query).all()]


def get_config(config_id: int) -> dict[str, Any]:
    ensure_default()
    with session() as store:
        row = store.get(ModelProviderConfig, config_id)
        if row is None:
            raise HTTPException(404, detail={"code": "model_config_not_found", "message": "模型配置不存在"})
        return _serialize(row)


def _write_row(store, payload: dict[str, Any], principal: AdminPrincipal, row: ModelProviderConfig | None = None):
    fields = dict(payload)
    fields.pop("timeout", None)
    fields["capabilities_json"] = json.dumps(fields.pop("capabilities", []), ensure_ascii=False)
    fields["default_roles_json"] = json.dumps(fields.pop("default_roles", []), ensure_ascii=False)
    fields["updated_at"] = datetime.now(timezone.utc)
    if row is None:
        row = ModelProviderConfig(**fields, created_by=principal.name)
        store.add(row)
    else:
        for key, value in fields.items():
            setattr(row, key, value)
    store.flush()
    return row


def create_config(payload: ModelConfigCreate, principal: AdminPrincipal) -> dict[str, Any]:
    db.init_db()
    with session(write=True) as store:
        row = _write_row(store, payload.model_dump(), principal)
        if payload.default_roles:
            _set_default_roles(store, row, payload.default_roles, principal)
        change(store, principal, "model_provider_config", row.id, {}, _safe_snapshot(row))
        return _serialize(row)


def update_config(config_id: int, payload: ModelConfigPatch, principal: AdminPrincipal) -> dict[str, Any]:
    db.init_db()
    with session(write=True) as store:
        row = store.get(ModelProviderConfig, config_id)
        if row is None:
            raise HTTPException(404, detail={"code": "model_config_not_found", "message": "模型配置不存在"})
        before = _safe_snapshot(row)
        values = payload.model_dump(exclude_unset=True)
        values.pop("timeout", None)
        roles = values.pop("default_roles", None)
        if values:
            _write_row(store, {**values, "capabilities": values.pop("capabilities", _json(row.capabilities_json)), "default_roles": _json(row.default_roles_json)}, principal, row)
        if roles is not None:
            _set_default_roles(store, row, roles, principal)
        change(store, principal, "model_provider_config", row.id, before, _safe_snapshot(row))
        return _serialize(row)


def delete_config(config_id: int, principal: AdminPrincipal) -> None:
    db.init_db()
    with session(write=True) as store:
        row = store.get(ModelProviderConfig, config_id)
        if row is None:
            raise HTTPException(404, detail={"code": "model_config_not_found", "message": "模型配置不存在"})
        before = _safe_snapshot(row)
        store.delete(row)
        store.flush()
        change(store, principal, "model_provider_config", config_id, before, {"deleted": True})


def _set_default_roles(
    store,
    row: ModelProviderConfig,
    roles: list[str],
    principal: AdminPrincipal | None = None,
) -> None:
    invalid = set(roles) - set(ROLES)
    if invalid:
        raise ValueError("default_roles 只能包含 main、vision、embedding")
    for other in store.scalars(select(ModelProviderConfig).where(ModelProviderConfig.id != row.id)).all():
        before = _safe_snapshot(other)
        current = [role for role in _json(other.default_roles_json) if role not in roles]
        if current == _json(other.default_roles_json):
            continue
        other.default_roles_json = json.dumps(current, ensure_ascii=False)
        if principal is not None:
            change(store, principal, "model_provider_config", other.id, before, _safe_snapshot(other))
    row.default_roles_json = json.dumps(roles, ensure_ascii=False)


def set_default(config_id: int, role: str, principal: AdminPrincipal) -> dict[str, Any]:
    if role not in ROLES:
        raise ValueError("role 只能是 main、vision、embedding")
    db.init_db()
    with session(write=True) as store:
        row = store.get(ModelProviderConfig, config_id)
        if row is None:
            raise HTTPException(404, detail={"code": "model_config_not_found", "message": "模型配置不存在"})
        if not row.enabled:
            raise ValueError("停用的模型配置不能设为默认")
        before = _safe_snapshot(row)
        roles = list(dict.fromkeys([*(_json(row.default_roles_json)), role]))
        _set_default_roles(store, row, roles, principal)
        change(store, principal, "model_provider_config.default", row.id, before, _safe_snapshot(row))
        return _serialize(row)


def set_enabled(config_id: int, enabled: bool, principal: AdminPrincipal) -> dict[str, Any]:
    return update_config(config_id, ModelConfigPatch(enabled=enabled), principal)


def probe_config(config_id: int, *, connection: bool = False) -> dict[str, Any]:
    config = get_config(config_id)
    capabilities = set(config["capabilities"])
    if config["embedding_model"]:
        capabilities.add("embedding")
    if config["vision_model"]:
        capabilities.add("vision")
    result = {
        "id": config_id,
        "provider_name": config["provider_name"],
        "model_name": config["model_name"],
        "capabilities": sorted(capabilities),
        "credential_configured": config["credential"]["configured"],
        "configuration_saved": True,
        "provider_reachable": None,
        "real_call_success": False,
        "real_call_checked": False,
        "mode": "mock",
        "ok": True,
    }
    key = ""
    if config.get("api_key_env"):
        key = (os.getenv(config["api_key_env"]) or "").strip()
    if not key:
        if connection and not result["credential_configured"]:
            result.update({"ok": True, "message": "未配置凭证，使用 mock 连接测试", "diagnostic": _diagnostic("no_key")})
        elif connection:
            result.update({"ok": True, "message": "凭证引用已配置，当前使用 mock 连接测试", "diagnostic": _diagnostic("no_key")})
        else:
            result["diagnostic"] = _diagnostic("no_key")
        _remember_probe(config_id, result)
        return result

    # A configured environment key enables a bounded OpenAI-compatible probe.
    # The key is sent only in the Authorization header and is never included in
    # an exception, response, log, or returned payload.
    try:
        endpoint = config["base_url"].rstrip("/") + "/models"
        is_coding_plan = "/api/coding/v3" in config["base_url"].rstrip("/").lower()
        with httpx.Client(timeout=float(config["timeout_seconds"]), trust_env=False) as client:
            response = client.get(endpoint, headers={"Authorization": f"Bearer {key}"})
            result["mode"] = "live"
            result["status_code"] = response.status_code
            result["provider_reachable"] = 200 <= response.status_code < 300
            diagnostic = _classify_response(response)
            # Coding Plan exposes the OpenAI-compatible chat endpoint but may
            # not expose a model-list endpoint. A 404 here proves the host was
            # reached; for a real-call probe continue to /chat/completions so
            # the configured Coding Plan model is actually tested.
            coding_models_missing = is_coding_plan and response.status_code == 404
            if coding_models_missing:
                result["provider_reachable"] = True
                diagnostic = _diagnostic("provider_reachable", status_code=response.status_code)
            if not result["provider_reachable"] and not coding_models_missing:
                result.update({"ok": False, "message": diagnostic["message"], "diagnostic": diagnostic})
                _remember_probe(config_id, result)
                return result
            if not connection:
                result.update({"ok": True, "message": diagnostic["message"] if coding_models_missing else "供应商可连接，但尚未执行真实模型调用", "diagnostic": diagnostic})
                _remember_probe(config_id, result)
                return result
            # A successful /models response only proves reachability. Run a
            # tiny model request before closing the client so the UI can
            # distinguish that state from real success.
            result["real_call_checked"] = True
            completion = client.post(
                config["base_url"].rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                # Reasoning models can spend a tiny budget entirely in
                # ``reasoning_content`` and leave the visible content empty.
                # Keep this bounded, but allow enough output for a final token.
                json={"model": config["model_name"], "messages":[{"role":"user","content":"请只回复：连接测试成功"}], "max_tokens": 128},
            )
            result["status_code"] = completion.status_code
            diagnostic = _classify_response(completion)
            if completion.status_code < 200 or completion.status_code >= 300:
                result.update({"ok": False, "message": diagnostic["message"], "diagnostic": diagnostic})
            else:
                try:
                    content = ((completion.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                except (ValueError, AttributeError, IndexError, TypeError):
                    content = ""
                if not str(content).strip():
                    diagnostic = _diagnostic("empty_response", status_code=completion.status_code)
                    result.update({"ok": False, "message": diagnostic["message"], "diagnostic": diagnostic})
                else:
                    result.update({"ok": True, "real_call_success": True, "message": "真实模型调用成功", "diagnostic": _diagnostic("ok", status_code=completion.status_code)})
    except (httpx.HTTPError, OSError, ValueError) as exc:
        diagnostic = _classify_exception(exc)
        result.update({"mode": "live", "ok": False, "message": diagnostic["message"], "diagnostic": diagnostic})
    except Exception as exc:  # noqa: BLE001 - control-plane probes must never crash the API
        # Keep the response safe even when an SDK/transport raises an
        # unexpected exception. Only the exception class is retained.
        diagnostic = _diagnostic("internal", detail=type(exc).__name__)
        result.update({"mode": "live", "ok": False, "message": diagnostic["message"], "diagnostic": diagnostic})
    _remember_probe(config_id, result)
    return result


def runtime_defaults() -> dict[str, dict[str, Any]]:
    """Return operator-selected non-preset defaults for gateway overlay.

    The preset is kept as a visible DeepSeek option but does not replace the
    legacy env/file routing until an operator selects a custom configuration.
    Only metadata and credential references leave this store; plaintext keys
    are resolved by ``ModelSpec`` from the configured environment variable.
    """
    try:
        ensure_default()
        with session() as store:
            rows = store.scalars(select(ModelProviderConfig).where(ModelProviderConfig.enabled.is_(True))).all()
            result: dict[str, dict[str, Any]] = {}
            for row in rows:
                if row.source == "preset":
                    continue
                # A row without a resolvable credential remains available to
                # the admin control plane, but must not displace the legacy
                # route in the runtime. This preserves mock/fallback behavior
                # when operators have not supplied a real secret yet.
                if not _credential_status(row)["configured"]:
                    continue
                for role in _json(row.default_roles_json):
                    if role in ROLES:
                        model_name = row.model_name
                        if role == "embedding" and row.embedding_model:
                            model_name = row.embedding_model
                        elif role == "vision" and row.vision_model:
                            model_name = row.vision_model
                        result[role] = {
                            "id": row.id,
                            "provider_name": row.provider_name,
                            "base_url": row.base_url,
                            "model_name": model_name,
                            "api_key_env": row.api_key_env,
                            "timeout_seconds": row.timeout_seconds,
                            "capabilities": _json(row.capabilities_json),
                        }
    except Exception:
        return {}
    return result

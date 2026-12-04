"""Admin-only model provider configuration control plane."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.agent.harness.admin import AdminPrincipal, AuditedAdminRoute, require_scope

from .model_config import (
    DefaultRoleBody,
    ModelConfigCreate,
    ModelConfigPatch,
    create_config,
    delete_config,
    get_config,
    list_configs,
    probe_config,
    set_default,
    set_enabled,
    update_config,
)

router = APIRouter(prefix="/api/admin/model-configs", tags=["admin-models"], route_class=AuditedAdminRoute)


def _refresh_gateway() -> None:
    """Drop in-process gateway state after an operator changes routing."""
    from app.gateway import config, limiter, providers

    config.reset_config_cache()
    providers.close_all()
    limiter.reset()


@router.get("", dependencies=[Depends(require_scope("models:read"))])
def list_model_configs():
    return {"ok": True, "status": "model_configs", "data": {"configs": list_configs()}}


@router.get("/defaults", dependencies=[Depends(require_scope("models:read"))])
def model_defaults():
    configs = list_configs(include_disabled=False)
    defaults = {"main": None, "vision": None, "embedding": None}
    for config in configs:
        for role in config.get("default_roles", []):
            if role in defaults:
                defaults[role] = config
    return {"ok": True, "status": "model_defaults", "data": {"defaults": defaults}}


@router.post("", status_code=201, dependencies=[Depends(require_scope("models:write"))])
def create_model_config(body: ModelConfigCreate, principal: AdminPrincipal = Depends(require_scope("models:write"))):
    result = create_config(body, principal)
    _refresh_gateway()
    return {"ok": True, "status": "model_config", "data": {"config": result}}


@router.get("/{config_id}", dependencies=[Depends(require_scope("models:read"))])
def model_config_detail(config_id: int):
    return {"ok": True, "status": "model_config", "data": {"config": get_config(config_id)}}


@router.patch("/{config_id}", dependencies=[Depends(require_scope("models:write"))])
def patch_model_config(config_id: int, body: ModelConfigPatch, principal: AdminPrincipal = Depends(require_scope("models:write"))):
    result = update_config(config_id, body, principal)
    _refresh_gateway()
    return {"ok": True, "status": "model_config", "data": {"config": result}}


@router.post("/{config_id}/disable", dependencies=[Depends(require_scope("models:write"))])
def disable_model_config(config_id: int, principal: AdminPrincipal = Depends(require_scope("models:write"))):
    result = set_enabled(config_id, False, principal)
    _refresh_gateway()
    return {"ok": True, "status": "model_config", "data": {"config": result}}


@router.post("/{config_id}/enable", dependencies=[Depends(require_scope("models:write"))])
def enable_model_config(config_id: int, principal: AdminPrincipal = Depends(require_scope("models:write"))):
    result = set_enabled(config_id, True, principal)
    _refresh_gateway()
    return {"ok": True, "status": "model_config", "data": {"config": result}}


@router.post("/{config_id}/set-default", dependencies=[Depends(require_scope("models:write"))])
def set_default_model_config(config_id: int, body: DefaultRoleBody, principal: AdminPrincipal = Depends(require_scope("models:write"))):
    result = set_default(config_id, body.role, principal)
    _refresh_gateway()
    return {"ok": True, "status": "model_config", "data": {"config": result}}


@router.delete("/{config_id}", dependencies=[Depends(require_scope("models:write"))])
def remove_model_config(config_id: int, principal: AdminPrincipal = Depends(require_scope("models:write"))):
    delete_config(config_id, principal)
    _refresh_gateway()
    return {"ok": True, "status": "model_config_deleted", "data": {"id": config_id}}


@router.post("/{config_id}/test-connection", dependencies=[Depends(require_scope("models:test"))])
def test_model_connection(config_id: int):
    # Reachability probe intentionally stops before a model completion. The
    # separate /test-call endpoint is the only status that can claim a real
    # model invocation succeeded.
    result = probe_config(config_id, connection=False)
    return {"ok": True, "status": "model_connection_test", "data": result}


@router.post("/{config_id}/test-call", dependencies=[Depends(require_scope("models:test"))])
def test_model_call(config_id: int):
    """Run a bounded real call and expose only its diagnostic state.

    A successful ``/models`` probe is not treated as a successful model call;
    ``probe_config(connection=True)`` performs both checks and never returns
    credentials, request bodies, or provider response text.
    """
    result = probe_config(config_id, connection=True)
    diagnostic = result.get("diagnostic") or {}
    return {
        "ok": True,
        "status": "model_call_test",
        "data": {
            "id": config_id,
            "ok": bool(result.get("real_call_success")),
            "configuration_saved": bool(result.get("configuration_saved", True)),
            "provider_reachable": result.get("provider_reachable"),
            "real_call_succeeded": bool(result.get("real_call_success")),
            # Keep both spellings while clients migrate; the explicit
            # ``real_call_succeeded`` field is preferred in new UI code.
            "real_call_success": bool(result.get("real_call_success")),
            "mode": "live" if result.get("real_call_success") else "mock",
            "diagnostic": diagnostic,
            "diagnostic_message": diagnostic.get("message") or result.get("message") or "真实调用未成功",
        },
    }


@router.post("/{config_id}/probe-capabilities", dependencies=[Depends(require_scope("models:test"))])
def probe_model_capabilities(config_id: int):
    result = probe_config(config_id, connection=False)
    return {"ok": True, "status": "model_capabilities", "data": result}

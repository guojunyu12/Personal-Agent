"""Authenticated normalized health-data endpoints."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status

from app.auth import require_user
from app.data_access import NotFound, user_scope
from app.models import ApiResponse

from . import health_data_service as service
from .health_data_schemas import (
    HealthConnectionConfirm,
    HealthConnectionCreate,
    HealthConnectionPatch,
    HealthDataConfirm,
    HealthDataImportRequest,
    HealthDataRecordCreate,
    HealthSyncRequest,
)

router = APIRouter(prefix="/api/fitness", tags=["fitness-health-data"])


def _run(uid: str, fn, *args, **kwargs):
    with user_scope(uid):
        return fn(*args, **kwargs)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "not_found", "message": "没有找到这条健康数据"})


@router.get("/health-data/status")
def provider_status(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_health_data_status", data=service.provider_status())


@router.get("/health-data/connections")
def connections(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_health_data_connections", data={"connections": _run(uid, service.list_connections, uid), "providers": service.provider_status()["providers"]})


@router.post("/health-data/connections", status_code=status.HTTP_201_CREATED)
def create_connection(body: HealthConnectionCreate, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        row, created = _run(uid, service.create_connection, uid, body)
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_health_connection", "message": str(exc)}) from exc
    return ApiResponse(status="fitness_health_connection", data={"connection": row, "idempotent_replay": not created})


@router.patch("/health-data/connections/{connection_id}")
def update_connection(connection_id: int, body: HealthConnectionPatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        row = _run(uid, service.patch_connection, uid, connection_id, body)
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_health_connection", "message": str(exc)}) from exc
    return ApiResponse(status="fitness_health_connection", data={"connection": row})


@router.post("/health-data/connections/{connection_id}/revoke")
def revoke_connection(connection_id: int, body: HealthConnectionConfirm, uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认撤销设备授权"})
    try:
        row = _run(uid, service.revoke_connection, uid, connection_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="fitness_health_connection_revoked", data={"connection": row})


@router.post("/health-data/connections/{connection_id}/sync", status_code=status.HTTP_201_CREATED)
def sync_connection(connection_id: int, body: HealthSyncRequest, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.sync_connection, uid, connection_id, body)
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_health_sync", "message": str(exc)}) from exc
    return ApiResponse(status="fitness_health_sync", data={"sync": result})


@router.get("/health-data/connections/{connection_id}/syncs")
def sync_history(connection_id: int, limit: int = Query(default=50, ge=1, le=200), uid: str = Depends(require_user)) -> ApiResponse:
    try:
        rows = _run(uid, service.list_sync_jobs, uid, connection_id, limit=limit)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="fitness_health_syncs", data={"syncs": rows})


@router.post("/health-data/syncs/{sync_id}/retry")
def retry_sync(sync_id: int, body: HealthSyncRequest, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.retry_sync, uid, sync_id, body)
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(409, detail={"code": "invalid_health_sync_retry", "message": str(exc)}) from exc
    return ApiResponse(status="fitness_health_sync_retry", data={"sync": result})


@router.post("/health-data", status_code=status.HTTP_201_CREATED)
def create_health_data(body: HealthDataRecordCreate, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        record, created = _run(uid, service.create_record, uid, body)
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_health_data", "message": str(exc)}) from exc
    return ApiResponse(status="fitness_health_data", data={"record": record, "idempotent_replay": not created})


@router.post("/health-data/import", status_code=status.HTTP_201_CREATED)
def import_health_data(body: HealthDataImportRequest, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.import_records, uid, body)
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_health_import", "message": str(exc)}) from exc
    return ApiResponse(status="fitness_health_data_import", data=result)


@router.get("/health-data")
def list_health_data(
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    data_type: str | None = Query(default=None, max_length=64),
    provider: str | None = Query(default=None, max_length=64),
    include_revoked: bool = Query(default=False),
    uid: str = Depends(require_user),
) -> ApiResponse:
    try:
        records = _run(uid, service.list_records, uid, start=start, end=end, data_type=data_type, provider=provider, include_revoked=include_revoked)
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_health_range", "message": str(exc)}) from exc
    return ApiResponse(status="fitness_health_data", data={"records": records, "mode": "manual/mock"})


@router.get("/health-data/import-failures")
def import_failures(limit: int = Query(default=100, ge=1, le=500), uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_health_data_import_failures", data={"failures": _run(uid, service.list_failures, uid, limit=limit)})


@router.post("/health-data/{record_id}/revoke")
def revoke_health_data(record_id: int, body: HealthDataConfirm, uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认撤销这条健康数据"})
    try:
        record = _run(uid, service.revoke_record, uid, record_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="fitness_health_data_revoked", data={"record": record})


@router.get("/health-data/{record_id}")
def get_health_data(record_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        record = _run(uid, service.get_record, uid, record_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="fitness_health_data", data={"record": record})


@router.delete("/health-data/{record_id}")
def delete_health_data(record_id: int, body: HealthDataConfirm = Body(default=HealthDataConfirm()), uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认删除这条健康数据"})
    try:
        _run(uid, service.delete_record, uid, record_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="fitness_health_data_deleted", data={"id": record_id})

"""Provider-neutral, user-scoped health data ingestion and history."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from io import StringIO
from typing import Any, Protocol

from sqlalchemy import select

from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal

from .health_data_schemas import (
    DEFAULT_UNITS,
    HealthConnectionCreate,
    HealthConnectionPatch,
    HealthDataImportRequest,
    HealthDataRecordCreate,
    HealthSyncRequest,
)
from .models import HealthDataImportFailure, HealthDataRecord, HealthDataSyncJob, HealthProviderConnection, now


_RANGES: dict[str, tuple[float, float]] = {
    "weight_kg": (1.0, 500.0),
    "body_fat_pct": (0.0, 100.0),
    "waist_cm": (1.0, 300.0),
    "hip_cm": (1.0, 300.0),
    "chest_cm": (1.0, 300.0),
    "arm_cm": (1.0, 150.0),
    "thigh_cm": (1.0, 200.0),
    "calf_cm": (1.0, 150.0),
    "steps": (0.0, 200_000.0),
    "heart_rate_bpm": (20.0, 250.0),
    "sleep_minutes": (0.0, 1_440.0),
    "activity_calories": (0.0, 20_000.0),
}


class HealthDataProvider(Protocol):
    """Adapter contract for future Apple Health and device providers."""

    name: str

    def rows(self, content: str) -> list[dict[str, Any]]: ...


class CsvHealthDataProvider:
    name = "csv"

    def rows(self, content: str) -> list[dict[str, Any]]:
        return [dict(row) for row in csv.DictReader(StringIO(content))]


class JsonHealthDataProvider:
    name = "json"

    def rows(self, content: str) -> list[dict[str, Any]]:
        value = json.loads(content)
        if isinstance(value, dict):
            value = value.get("records", value.get("data", value))
        if not isinstance(value, list):
            raise ValueError("JSON 导入内容必须是记录数组或包含 records 数组")
        return [row for row in value if isinstance(row, dict)]


PROVIDERS: dict[str, HealthDataProvider] = {
    "csv": CsvHealthDataProvider(),
    "json": JsonHealthDataProvider(),
}


def _uid(value: str) -> str:
    uid = str(value or "").strip()
    if not uid:
        raise ValueError("user_id required")
    return uid


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _parse_json(raw: str | None, fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def _anomalies(data_type: str, value: float) -> list[str]:
    low, high = _RANGES.get(data_type, (0.0, float("inf")))
    flags: list[str] = []
    if value < low or value > high:
        flags.append("out_of_expected_range")
    if data_type in {"steps", "sleep_minutes", "activity_calories"} and value == 0:
        flags.append("zero_value")
    return flags


def _record_dict(row: HealthDataRecord) -> dict[str, Any]:
    metadata = _parse_json(row.payload_json, {})
    flags = _parse_json(row.anomaly_flags_json, [])
    if not isinstance(metadata, dict):
        metadata = {}
    if not isinstance(flags, list):
        flags = []
    return {
        "id": row.id,
        "provider": row.provider,
        "device_id": row.device_id,
        "data_type": row.data_type,
        "observed_at": _iso(row.observed_at),
        "value": row.value,
        "unit": row.unit,
        "source_ref": row.source_ref,
        "metadata": metadata,
        "anomaly_flags": flags,
        "status": row.status,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _failure_dict(row: HealthDataImportFailure) -> dict[str, Any]:
    return {
        "id": row.id,
        "provider": row.provider,
        "source_ref": row.source_ref,
        "row_number": row.row_number,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "created_at": _iso(row.created_at),
    }


def _audit(uid: str, action: str, *, entity_id: int | None = None, fields: list[str] | None = None) -> None:
    """Audit metadata only; never put health values or raw imports in traces."""
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id=f"fitness-health-data:{action}",
            user_id=uid,
            intent="fitness_health_data",
            tool=action,
            params={"entity_id": str(entity_id or ""), "fields": sorted(fields or [])},
            result_summary="health data operation completed",
        )
    except Exception:
        return


def _normalize_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _metadata_hash(metadata: dict[str, Any]) -> dict[str, Any]:
    """Keep source metadata bounded and attach a stable non-secret fingerprint."""
    blocked = ("token", "api_key", "apikey", "authorization", "credential", "secret", "password", "key")
    safe = {
        str(key): value
        for key, value in metadata.items()
        if not any(term in str(key).lower() for term in blocked)
    }
    encoded = json.dumps(safe, ensure_ascii=False, sort_keys=True, default=str)[:4096]
    return {"source_metadata_hash": hashlib.sha256(encoded.encode("utf-8")).hexdigest()}


def create_record(uid: str, payload: HealthDataRecordCreate) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    metadata = _metadata_hash(payload.metadata)
    flags = _anomalies(payload.data_type, payload.value)
    key = payload.idempotency_key
    with SessionLocal() as session, session.begin():
        existing = session.scalar(select(HealthDataRecord).where(HealthDataRecord.user_id == uid, HealthDataRecord.idempotency_key == key))
        if existing is not None:
            return _record_dict(existing), False
        duplicate = session.scalar(
            select(HealthDataRecord).where(
                HealthDataRecord.user_id == uid,
                HealthDataRecord.provider == payload.provider,
                HealthDataRecord.device_id == payload.device_id,
                HealthDataRecord.data_type == payload.data_type,
                HealthDataRecord.observed_at == payload.observed_at,
            )
        )
        if duplicate is not None:
            return _record_dict(duplicate), False
        row = HealthDataRecord(
            user_id=uid,
            provider=payload.provider,
            device_id=payload.device_id,
            data_type=payload.data_type,
            observed_at=payload.observed_at,
            value=payload.value,
            unit=payload.unit or DEFAULT_UNITS[payload.data_type],
            source_ref=payload.source_ref,
            payload_json=json.dumps(metadata, ensure_ascii=False, sort_keys=True),
            anomaly_flags_json=json.dumps(flags, ensure_ascii=False),
            idempotency_key=key,
            status="active",
        )
        session.add(row)
        session.flush()
        result = _record_dict(row)
    _audit(uid, "fitness.health_data.create", entity_id=result["id"], fields=["provider", "device_id", "data_type", "observed_at", "unit"])
    return result, True


def _row_payload(row: dict[str, Any], request: HealthDataImportRequest, index: int) -> HealthDataRecordCreate:
    provider = str(row.get("provider") or request.provider)
    if provider not in {"manual", "mock", "csv", "json", "apple_health", "smart_scale", "other"}:
        provider = "other"
    device_id = str(row.get("device_id") or request.device_id)
    source_ref = str(row.get("source_ref") or request.source_ref)
    key = str(row.get("idempotency_key") or f"{request.idempotency_key}:{index}")
    return HealthDataRecordCreate(
        provider=provider,
        device_id=device_id,
        data_type=row.get("data_type") or row.get("type"),
        observed_at=_normalize_datetime(row.get("observed_at") or row.get("timestamp") or row.get("date")),
        value=row.get("value"),
        unit=row.get("unit"),
        source_ref=source_ref,
        metadata=row.get("metadata") if isinstance(row.get("metadata"), dict) else {},
        idempotency_key=key[:128],
    )


def import_records(uid: str, request: HealthDataImportRequest) -> dict[str, Any]:
    uid = _uid(uid)
    if request.provider in _PENDING_PROVIDERS:
        _save_failure(uid, request, None, "adapter_pending", "该设备适配器尚未接入")
        raise ValueError("该设备适配器尚未接入")
    provider = PROVIDERS.get(request.format)
    if provider is None:
        raise ValueError("暂不支持该导入格式")
    try:
        rows = provider.rows(request.content)
    except Exception as exc:
        _save_failure(uid, request, None, "invalid_file", "导入文件格式无效")
        raise ValueError("导入文件格式无效") from exc
    created = 0
    replayed = 0
    failures = 0
    ids: list[int] = []
    for index, raw in enumerate(rows, start=1):
        try:
            payload = _row_payload(raw, request, index)
            record, was_created = create_record(uid, payload)
            ids.append(int(record["id"]))
            created += int(was_created)
            replayed += int(not was_created)
        except Exception as exc:
            failures += 1
            code = "validation_error" if isinstance(exc, ValueError) else "persistence_error"
            _save_failure(uid, request, index, code, "第 %d 行导入失败" % index)
    _audit(uid, "fitness.health_data.import", fields=["provider", "format", "record_count", "failure_count"])
    return {
        "provider": request.provider,
        "format": request.format,
        "mode": "mock" if request.provider == "mock" else "manual" if request.provider == "manual" else "adapter_pending" if request.provider in {"apple_health", "smart_scale"} else "import",
        "created_count": created,
        "replayed_count": replayed,
        "failure_count": failures,
        "record_ids": ids,
    }


def _save_failure(uid: str, request: HealthDataImportRequest, row_number: int | None, code: str, message: str) -> None:
    db.init_db()
    with SessionLocal() as session, session.begin():
        session.add(HealthDataImportFailure(user_id=uid, provider=request.provider, source_ref=request.source_ref, idempotency_key=request.idempotency_key, row_number=row_number, error_code=code, error_message=message[:256]))


def list_records(uid: str, *, start: datetime | None = None, end: datetime | None = None, data_type: str | None = None, provider: str | None = None, include_revoked: bool = False) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        statement = select(HealthDataRecord).where(HealthDataRecord.user_id == uid)
        if start is not None:
            statement = statement.where(HealthDataRecord.observed_at >= _normalize_datetime(start))
        if end is not None:
            statement = statement.where(HealthDataRecord.observed_at <= _normalize_datetime(end))
        if data_type:
            statement = statement.where(HealthDataRecord.data_type == data_type)
        if provider:
            statement = statement.where(HealthDataRecord.provider == provider)
        if not include_revoked:
            statement = statement.where(HealthDataRecord.status == "active")
        rows = session.scalars(statement.order_by(HealthDataRecord.observed_at.asc(), HealthDataRecord.id.asc())).all()
        return [_record_dict(row) for row in rows]


def get_record(uid: str, record_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(HealthDataRecord).where(HealthDataRecord.user_id == uid, HealthDataRecord.id == record_id))
        if row is None:
            raise NotFound()
        return _record_dict(row)


def revoke_record(uid: str, record_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(HealthDataRecord).where(HealthDataRecord.user_id == uid, HealthDataRecord.id == record_id))
        if row is None:
            raise NotFound()
        row.status = "revoked"
        row.updated_at = now()
        result = _record_dict(row)
    _audit(uid, "fitness.health_data.revoke", entity_id=record_id)
    return result


def delete_record(uid: str, record_id: int) -> None:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(HealthDataRecord).where(HealthDataRecord.user_id == uid, HealthDataRecord.id == record_id))
        if row is None:
            raise NotFound()
        session.delete(row)
    _audit(uid, "fitness.health_data.delete", entity_id=record_id)


def list_failures(uid: str, *, limit: int = 100) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        rows = session.scalars(select(HealthDataImportFailure).where(HealthDataImportFailure.user_id == uid).order_by(HealthDataImportFailure.id.desc()).limit(max(1, min(limit, 500)))).all()
        return [_failure_dict(row) for row in rows]


def provider_status() -> dict[str, Any]:
    return {
        "mode": "manual/mock",
        "providers": [
            {"provider": "manual", "status": "manual/mock", "authorization": "not_required", "authorization_status": "not_required"},
            {"provider": "mock", "status": "manual/mock", "authorization": "not_required", "authorization_status": "not_required"},
            {"provider": "csv", "status": "connected", "authorization": "not_required", "authorization_status": "not_required"},
            {"provider": "json", "status": "connected", "authorization": "not_required", "authorization_status": "not_required"},
            {"provider": "apple_health", "status": "adapter_pending", "authorization": "not_available", "authorization_status": "not_available"},
            {"provider": "smart_scale", "status": "adapter_pending", "authorization": "not_available", "authorization_status": "not_available"},
        ],
    }


_CONNECTION_STATUSES = {"connected", "manual/mock", "adapter_pending", "failed", "revoked"}
_PENDING_PROVIDERS = {"apple_health", "smart_scale"}


def _safe_settings(value: Any) -> dict[str, Any]:
    """Keep only bounded, non-secret connection metadata."""
    if not isinstance(value, dict):
        return {}
    safe: dict[str, Any] = {}
    blocked = ("key", "token", "secret", "password", "credential", "authorization")
    for key, item in value.items():
        name = str(key).strip()[:64]
        if not name or any(part in name.lower() for part in blocked):
            continue
        if isinstance(item, (str, int, float, bool)) or item is None:
            candidate = {**safe, name: item}
            # Bound metadata without slicing JSON (which could produce an
            # invalid document and turn a harmless large payload into a 500).
            if len(json.dumps(candidate, ensure_ascii=False, default=str)) > 2000:
                break
            safe = candidate
    return safe


def _connection_dict(row: HealthProviderConnection) -> dict[str, Any]:
    settings = _parse_json(row.settings_json, {})
    if not isinstance(settings, dict):
        settings = {}
    return {
        "id": row.id,
        "provider": row.provider,
        "device_id": row.device_id,
        "display_name": row.display_name,
        "status": row.status,
        "authorization_status": row.authorization_status,
        "last_sync_at": _iso(row.last_sync_at),
        "last_success_at": _iso(row.last_success_at),
        "last_error": {"code": row.last_error_code, "message": row.last_error_message} if row.last_error_code else None,
        "sync_attempts": row.sync_attempts,
        "settings": settings,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _sync_dict(row: HealthDataSyncJob) -> dict[str, Any]:
    return {
        "id": row.id,
        "connection_id": row.connection_id,
        "provider": row.provider,
        "device_id": row.device_id,
        "format": row.format,
        "status": row.status,
        "content_hash": row.content_hash,
        "requested_at": _iso(row.requested_at),
        "completed_at": _iso(row.completed_at),
        "records_created": row.records_created,
        "records_replayed": row.records_replayed,
        "failure_count": row.failure_count,
        "error": {"code": row.error_code, "message": row.error_message} if row.error_code else None,
        "created_at": _iso(row.created_at),
    }


def _initial_connection_state(provider: str) -> tuple[str, str]:
    if provider in _PENDING_PROVIDERS:
        return "adapter_pending", "not_available"
    if provider in {"csv", "json"}:
        return "connected", "not_required"
    return "manual/mock", "not_required"


def create_connection(uid: str, payload: HealthConnectionCreate) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    status, authorization = _initial_connection_state(payload.provider)
    settings = _safe_settings(payload.settings)
    with SessionLocal() as session, session.begin():
        replay = session.scalar(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.idempotency_key == payload.idempotency_key))
        if replay is not None:
            return _connection_dict(replay), False
        existing = session.scalar(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.provider == payload.provider, HealthProviderConnection.device_id == payload.device_id))
        if existing is not None:
            existing.display_name = payload.display_name or existing.display_name
            existing.settings_json = json.dumps(settings, ensure_ascii=False, sort_keys=True)
            existing.updated_at = now()
            return _connection_dict(existing), False
        row = HealthProviderConnection(
            user_id=uid,
            provider=payload.provider,
            device_id=payload.device_id,
            display_name=payload.display_name or payload.device_id,
            status=status,
            authorization_status=authorization,
            idempotency_key=payload.idempotency_key,
            settings_json=json.dumps(settings, ensure_ascii=False, sort_keys=True),
        )
        session.add(row)
        session.flush()
        result = _connection_dict(row)
    _audit(uid, "fitness.health_provider.create", entity_id=result["id"], fields=["provider", "device_id", "status"])
    return result, True


def list_connections(uid: str) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        rows = session.scalars(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid).order_by(HealthProviderConnection.id.desc())).all()
        return [_connection_dict(row) for row in rows]


def get_connection(uid: str, connection_id: int) -> HealthProviderConnection:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.id == connection_id))
        if row is None:
            raise NotFound()
        # Return a detached-safe copy through a small dict is not suitable for
        # mutation paths; callers use this only for ownership checks.
        session.expunge(row)
        return row


def patch_connection(uid: str, connection_id: int, payload: HealthConnectionPatch) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.id == connection_id))
        if row is None:
            raise NotFound()
        if payload.display_name is not None:
            row.display_name = payload.display_name.strip()
        if payload.settings is not None:
            row.settings_json = json.dumps(_safe_settings(payload.settings), ensure_ascii=False, sort_keys=True)
        if payload.enabled is False and row.status != "revoked":
            row.status = "failed"
            row.last_error_code = "paused"
            row.last_error_message = "连接已暂停"
        elif payload.enabled is True and row.status == "failed" and row.last_error_code == "paused":
            row.status, row.last_error_code, row.last_error_message = _initial_connection_state(row.provider)[0], "", ""
        row.updated_at = now()
        result = _connection_dict(row)
    _audit(uid, "fitness.health_provider.update", entity_id=connection_id, fields=["display_name", "settings", "status"])
    return result


def revoke_connection(uid: str, connection_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.id == connection_id))
        if row is None:
            raise NotFound()
        row.status = "revoked"
        row.authorization_status = "revoked"
        row.updated_at = now()
        result = _connection_dict(row)
    _audit(uid, "fitness.health_provider.revoke", entity_id=connection_id, fields=["provider", "device_id"])
    return result


def sync_connection(uid: str, connection_id: int, payload: HealthSyncRequest) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    content_hash = hashlib.sha256(payload.content.encode("utf-8")).hexdigest()
    with SessionLocal() as session, session.begin():
        connection = session.scalar(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.id == connection_id))
        if connection is None:
            raise NotFound()
        existing = session.scalar(select(HealthDataSyncJob).where(HealthDataSyncJob.user_id == uid, HealthDataSyncJob.idempotency_key == payload.idempotency_key))
        if existing is not None:
            return _sync_dict(existing)
        job = HealthDataSyncJob(user_id=uid, connection_id=connection.id, provider=connection.provider, device_id=connection.device_id, format=payload.format, status="pending", content_hash=content_hash, idempotency_key=payload.idempotency_key)
        session.add(job)
        connection.sync_attempts = int(connection.sync_attempts or 0) + 1
        connection.last_sync_at = now()
        session.flush()
        job_id = job.id
        # Capture values before the transaction closes. SQLAlchemy expires
        # detached ORM attributes on commit, so using ``connection`` outside
        # this session can raise DetachedInstanceError.
        connection_status = connection.status
        connection_provider = connection.provider
        connection_device_id = connection.device_id
    if connection_status == "revoked":
        return _finish_sync(uid, job_id, "failed", error_code="authorization_revoked", error_message="设备授权已撤销")
    if connection_provider in _PENDING_PROVIDERS:
        return _finish_sync(uid, job_id, "failed", error_code="adapter_pending", error_message="该设备适配器尚未接入")
    try:
        import_key = f"sync:{hashlib.sha256(f'{uid}:{job_id}'.encode()).hexdigest()}"
        request = HealthDataImportRequest(provider=connection_provider, device_id=connection_device_id, format=payload.format, content=payload.content, source_ref=payload.source_ref, idempotency_key=import_key)
        result = import_records(uid, request)
        if result["failure_count"]:
            return _finish_sync(
                uid,
                job_id,
                "failed",
                created=result["created_count"],
                replayed=result["replayed_count"],
                failures=result["failure_count"],
                error_code="row_validation_error",
                error_message="部分数据导入失败，请修正后重试",
            )
        return _finish_sync(uid, job_id, "succeeded", created=result["created_count"], replayed=result["replayed_count"], failures=result["failure_count"])
    except Exception as exc:
        return _finish_sync(uid, job_id, "failed", error_code="sync_failed", error_message="同步失败，请检查文件格式后重试")


def _finish_sync(uid: str, job_id: int, status: str, *, created: int = 0, replayed: int = 0, failures: int = 0, error_code: str = "", error_message: str = "") -> dict[str, Any]:
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(HealthDataSyncJob).where(HealthDataSyncJob.user_id == uid, HealthDataSyncJob.id == job_id))
        if row is None:
            raise NotFound()
        row.status, row.completed_at = status, now()
        row.records_created, row.records_replayed, row.failure_count = int(created), int(replayed), int(failures)
        row.error_code, row.error_message = error_code[:64], error_message[:256]
        connection = session.scalar(select(HealthProviderConnection).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.id == row.connection_id))
        if connection is not None:
            if status == "succeeded":
                connection.status, connection.authorization_status = "connected", "not_required"
                connection.last_success_at, connection.last_error_code, connection.last_error_message = now(), "", ""
            else:
                connection.status, connection.last_error_code, connection.last_error_message = "failed", error_code[:64], error_message[:256]
            connection.updated_at = now()
        result = _sync_dict(row)
    _audit(uid, "fitness.health_provider.sync", entity_id=job_id, fields=["provider", "device_id", "status", "records_created", "failure_count"])
    return result


def list_sync_jobs(uid: str, connection_id: int | None = None, *, limit: int = 50) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        if connection_id is not None:
            owned = session.scalar(select(HealthProviderConnection.id).where(HealthProviderConnection.user_id == uid, HealthProviderConnection.id == connection_id))
            if owned is None:
                raise NotFound()
        query = select(HealthDataSyncJob).where(HealthDataSyncJob.user_id == uid)
        if connection_id is not None:
            query = query.where(HealthDataSyncJob.connection_id == connection_id)
        rows = session.scalars(query.order_by(HealthDataSyncJob.id.desc()).limit(max(1, min(limit, 200)))).all()
        return [_sync_dict(row) for row in rows]


def retry_sync(uid: str, job_id: int, payload: HealthSyncRequest) -> dict[str, Any]:
    uid = _uid(uid)
    with SessionLocal() as session:
        row = session.scalar(select(HealthDataSyncJob).where(HealthDataSyncJob.user_id == uid, HealthDataSyncJob.id == job_id))
        if row is None:
            raise NotFound()
        if row.status != "failed":
            raise ValueError("只有失败的同步任务可以重试")
        connection_id = row.connection_id
    return sync_connection(uid, connection_id, payload)

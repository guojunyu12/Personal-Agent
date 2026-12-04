"""Provider-neutral notification channels for fitness reminders.

The default implementation is deliberately conservative: in-app delivery is
recorded as ``manual/mock`` and external channels remain ``adapter_pending``
until a real provider is added. Delivery rows contain only hashes, lengths and
status metadata; message bodies and credentials never enter this store.
"""
from __future__ import annotations

from datetime import datetime, time, timezone
import hashlib
import json
import re
import re
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal
from app.agent.proactive import store as proactive_store

from .reminder_models import (
    FitnessNotificationChannel,
    FitnessNotificationDelivery,
    FitnessReminder,
    now,
)

CHANNELS = ("in_app", "email", "imessage", "sms", "push", "feishu", "wechat")
EXTERNAL_CHANNELS = set(CHANNELS) - {"in_app"}
DELIVERY_STATUSES = {"mock", "sent", "adapter_pending", "failed", "cancelled", "skipped"}


def _error_summary(value: Any) -> str:
    """Return a short, credential-safe provider error summary."""
    if isinstance(value, BaseException):
        text = type(value).__name__
    else:
        text = str(value or "")
    text = re.sub(r"(?i)(authorization|bearer|api[_-]?key|token|secret)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", text)
    text = re.sub(r"\b[A-Za-z0-9_-]{32,}\b", "[redacted]", text)
    return text[:256]


class NotificationProvider(Protocol):
    name: str
    mode: str

    def send(self, *, title: str, body: str) -> dict[str, Any]: ...


class InAppProvider:
    name = "in_app"
    mode = "manual/mock"

    def send(self, *, title: str, body: str) -> dict[str, Any]:
        # The existing proactive inbox is the actual in-app sink. The caller
        # records only the fact that it was prepared, never the body.
        return {"status": "mock", "mode": self.mode, "sent": False}


class PendingProvider:
    def __init__(self, name: str):
        self.name = name
        self.mode = "adapter_pending"

    def send(self, *, title: str, body: str) -> dict[str, Any]:
        return {
            "status": "adapter_pending",
            "mode": self.mode,
            "sent": False,
            "error": "通知渠道尚未连接，未发送",
        }


def provider_for(channel: str) -> NotificationProvider:
    if channel == "in_app":
        return InAppProvider()
    return PendingProvider(channel)


def _uid(value: str) -> str:
    uid = str(value or "").strip()
    if not uid:
        raise ValueError("user_id required")
    return uid


def _audit(uid: str, action: str, *, channel: str = "", delivery_id: int | None = None) -> None:
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id=f"fitness-notification:{action}",
            user_id=uid,
            intent="fitness_notification",
            tool=action,
            params={"channel": channel, "delivery_id": str(delivery_id or "")},
            result_summary="notification channel operation completed",
        )
    except Exception:
        return


def _default_status(channel: str) -> str:
    return "manual/mock" if channel == "in_app" else "adapter_pending"


def _channel_dict(row: FitnessNotificationChannel | None, channel: str) -> dict[str, Any]:
    if row is None:
        return {
            "channel": channel,
            "status": _default_status(channel),
            "mode": _default_status(channel),
            "authorized": channel == "in_app",
            "enabled": True,
            "paused": False,
            "timezone": "Asia/Shanghai",
            "quiet_start": "22:00",
            "quiet_end": "07:00",
            "provider_ref": "",
            "last_error": None,
            "last_test_at": None,
            "last_sent_at": None,
        }
    status = row.status or _default_status(channel)
    return {
        "id": row.id,
        "channel": row.channel,
        "status": status,
        "mode": status,
        "authorized": bool(row.authorized),
        "enabled": bool(row.enabled),
        "paused": bool(row.paused),
        "timezone": row.timezone,
        "quiet_start": row.quiet_start,
        "quiet_end": row.quiet_end,
        "provider_ref": row.provider_ref or "",
        "last_error": row.last_error or None,
        "last_test_at": row.last_test_at.isoformat() if row.last_test_at else None,
        "last_sent_at": row.last_sent_at.isoformat() if row.last_sent_at else None,
    }


def _delivery_dict(row: FitnessNotificationDelivery) -> dict[str, Any]:
    return {
        "id": row.id,
        "reminder_id": row.reminder_id,
        "occurrence_key": row.occurrence_key,
        "channel": row.channel,
        "status": row.status,
        "mode": row.mode,
        "attempts": row.attempts,
        "max_attempts": row.max_attempts,
        "payload_hash": row.payload_hash,
        "message_length": row.message_length,
        "last_error": row.last_error or None,
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _payload_fingerprint(title: str, body: str) -> tuple[str, int]:
    text = f"{title}\n{body}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), len(body or "")


def _quiet(row: dict[str, Any], instant: datetime) -> bool:
    try:
        local = instant.astimezone(ZoneInfo(row["timezone"]))
        current = local.time()
        sh, sm = (int(x) for x in row["quiet_start"].split(":", 1))
        eh, em = (int(x) for x in row["quiet_end"].split(":", 1))
        start, end = time(sh, sm), time(eh, em)
        return current >= start or current < end if start > end else start <= current < end
    except Exception:
        return False


def list_channels(uid: str) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        rows = {row.channel: row for row in session.scalars(select(FitnessNotificationChannel).where(FitnessNotificationChannel.user_id == uid)).all()}
    return [_channel_dict(rows.get(channel), channel) for channel in CHANNELS]


def get_channel(uid: str, channel: str) -> dict[str, Any]:
    uid = _uid(uid)
    if channel not in CHANNELS:
        raise ValueError("不支持的通知渠道")
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(FitnessNotificationChannel).where(FitnessNotificationChannel.user_id == uid, FitnessNotificationChannel.channel == channel))
    return _channel_dict(row, channel)


def update_channel(uid: str, channel: str, patch: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(uid)
    if channel not in CHANNELS:
        raise ValueError("不支持的通知渠道")
    allowed = {"authorized", "enabled", "paused", "timezone", "quiet_start", "quiet_end", "provider_ref"}
    if set(patch) - allowed:
        raise ValueError("包含不支持的通知渠道字段")
    data = get_channel(uid, channel)
    data.update({key: value for key, value in patch.items() if value is not None})
    try:
        ZoneInfo(str(data["timezone"]))
    except Exception:
        raise ValueError("时区无效") from None
    for key in ("quiet_start", "quiet_end"):
        raw = str(data.get(key) or "")
        try:
            hour, minute = (int(x) for x in raw.split(":", 1))
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError
            data[key] = f"{hour:02d}:{minute:02d}"
        except (ValueError, TypeError):
            raise ValueError("静默时段必须使用 HH:MM 格式") from None
    status = "manual/mock" if channel == "in_app" else "adapter_pending"
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessNotificationChannel).where(FitnessNotificationChannel.user_id == uid, FitnessNotificationChannel.channel == channel))
        if row is None:
            row = FitnessNotificationChannel(user_id=uid, channel=channel)
            session.add(row)
        row.status = status
        row.authorized = bool(data.get("authorized", channel == "in_app"))
        row.enabled = bool(data.get("enabled", True))
        row.paused = bool(data.get("paused", False))
        row.timezone = str(data["timezone"])
        row.quiet_start = str(data["quiet_start"])
        row.quiet_end = str(data["quiet_end"])
        row.provider_ref = str(data.get("provider_ref") or "")[:128]
        row.last_error = "" if row.authorized or channel == "in_app" else "等待渠道授权或适配器配置"
        session.flush()
        result = _channel_dict(row, channel)
    _audit(uid, "fitness.notification.channel.update", channel=channel)
    return result


def pause_channel(uid: str, channel: str) -> dict[str, Any]:
    return update_channel(uid, channel, {"paused": True})


def resume_channel(uid: str, channel: str) -> dict[str, Any]:
    return update_channel(uid, channel, {"paused": False})


def _get_delivery(session, uid: str, reminder_id: int, occurrence_key: str, channel: str):
    return session.scalar(select(FitnessNotificationDelivery).where(
        FitnessNotificationDelivery.user_id == uid,
        FitnessNotificationDelivery.reminder_id == reminder_id,
        FitnessNotificationDelivery.occurrence_key == occurrence_key,
        FitnessNotificationDelivery.channel == channel,
    ))


def dispatch_reminder(uid: str, reminder: dict[str, Any] | FitnessReminder, *, channels: list[str] | None = None, at: datetime | None = None, quiet_settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Create one redacted delivery ledger row per reminder/channel.

    External adapters intentionally return ``adapter_pending`` until a real
    provider is configured; no response claims that a message was sent.
    """
    uid = _uid(uid)
    data = reminder if isinstance(reminder, dict) else {
        "id": reminder.id, "period_key": reminder.period_key, "channel": reminder.channel,
        "title": reminder.title, "body": reminder.body, "status": reminder.status,
    }
    if data.get("status") in {"cancelled", "completed", "skipped"}:
        return []
    selected = list(channels or ([data.get("channel")] if data.get("channel") else ["in_app"]))
    selected = [channel for channel in selected if channel in CHANNELS]
    instant = at or now()
    digest, length = _payload_fingerprint(str(data.get("title") or ""), str(data.get("body") or ""))
    outputs: list[dict[str, Any]] = []
    db.init_db()
    with SessionLocal() as session, session.begin():
        settings = {row.channel: row for row in session.scalars(select(FitnessNotificationChannel).where(FitnessNotificationChannel.user_id == uid, FitnessNotificationChannel.channel.in_(selected))).all()}
        for channel in selected:
            row = settings.get(channel)
            config = _channel_dict(row, channel)
            if row is None and quiet_settings:
                for key in ("timezone", "quiet_start", "quiet_end"):
                    if quiet_settings.get(key):
                        config[key] = quiet_settings[key]
            occurrence = str(data.get("period_key") or data.get("due_at") or data.get("id"))
            existing = _get_delivery(session, uid, int(data["id"]), occurrence, channel)
            if existing:
                outputs.append(_delivery_dict(existing))
                continue
            status, mode, error = "pending", _default_status(channel), ""
            if not config["enabled"] or config["paused"]:
                status, error = "skipped", "渠道已暂停或停用"
            elif _quiet(config, instant):
                status, error = "skipped", "当前处于静默时段"
            else:
                try:
                    result = provider_for(channel).send(title=str(data.get("title") or ""), body=str(data.get("body") or ""))
                    status = str(result.get("status") or "adapter_pending")
                    mode = str(result.get("mode") or mode)
                    error = _error_summary(result.get("error"))
                except Exception as exc:
                    status, error = "failed", _error_summary(exc)
            delivery = FitnessNotificationDelivery(
                user_id=uid, reminder_id=int(data["id"]), occurrence_key=occurrence,
                channel=channel, status=status, mode=mode, attempts=1,
                payload_hash=digest, message_length=length, last_error=error,
                sent_at=instant if status == "sent" else None,
            )
            session.add(delivery)
            session.flush()
            outputs.append(_delivery_dict(delivery))
    for item in outputs:
        _audit(uid, "fitness.notification.delivery", channel=str(item["channel"]), delivery_id=item["id"])
    return outputs


def list_deliveries(uid: str, *, reminder_id: int | None = None, channel: str | None = None) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        query = select(FitnessNotificationDelivery).where(FitnessNotificationDelivery.user_id == uid)
        if reminder_id is not None:
            query = query.where(FitnessNotificationDelivery.reminder_id == reminder_id)
        if channel:
            if channel not in CHANNELS:
                raise ValueError("不支持的通知渠道")
            query = query.where(FitnessNotificationDelivery.channel == channel)
        rows = session.scalars(query.order_by(FitnessNotificationDelivery.id.desc()).limit(200)).all()
        return [_delivery_dict(row) for row in rows]


def cancel_for_reminder(uid: str, reminder_id: int) -> int:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        rows = session.scalars(select(FitnessNotificationDelivery).where(FitnessNotificationDelivery.user_id == uid, FitnessNotificationDelivery.reminder_id == reminder_id, FitnessNotificationDelivery.status.not_in(["sent", "mock", "cancelled"]))).all()
        for row in rows:
            row.status = "cancelled"
            row.last_error = "提醒已取消"
            row.updated_at = now()
        return len(rows)


def retry_delivery(uid: str, delivery_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessNotificationDelivery).where(FitnessNotificationDelivery.user_id == uid, FitnessNotificationDelivery.id == delivery_id))
        if row is None:
            raise NotFound()
        if row.status == "cancelled":
            raise ValueError("已取消的通知不能重试")
        if row.status in {"sent", "mock"}:
            return _delivery_dict(row)
        if row.attempts >= row.max_attempts:
            raise ValueError("已达到最大重试次数")
        row.attempts += 1
        row.status = "mock" if row.channel == "in_app" else "adapter_pending"
        row.mode = _default_status(row.channel)
        row.last_error = "渠道尚未连接，未发送" if row.channel != "in_app" else ""
        row.sent_at = now() if row.status == "sent" else None
        row.updated_at = now()
        result = _delivery_dict(row)
    _audit(uid, "fitness.notification.delivery.retry", channel=result["channel"], delivery_id=delivery_id)
    return result


def test_channel(uid: str, channel: str, idempotency_key: str) -> dict[str, Any]:
    uid = _uid(uid)
    if channel not in CHANNELS:
        raise ValueError("不支持的通知渠道")
    digest, length = _payload_fingerprint("健身助手通知测试", "这是一次脱敏测试消息。")
    # A test delivery uses reminder_id=0 and an idempotency-derived occurrence;
    # it never stores the message body or sends to an external provider.
    occurrence = f"test:{idempotency_key}"
    db.init_db()
    with SessionLocal() as session, session.begin():
        config_row = session.scalar(select(FitnessNotificationChannel).where(FitnessNotificationChannel.user_id == uid, FitnessNotificationChannel.channel == channel))
        config = _channel_dict(config_row, channel)
        existing = _get_delivery(session, uid, 0, occurrence, channel)
        if existing:
            return {"channel": channel, "sent": existing.status == "sent", "status": existing.status, "mode": existing.mode, "delivery": _delivery_dict(existing), "message": "已使用相同幂等键完成测试"}
        if config["paused"] or not config["enabled"]:
            status, mode, error = "skipped", _default_status(channel), "渠道已暂停或停用"
        else:
            try:
                result = provider_for(channel).send(title="健身助手通知测试", body="这是一次脱敏测试消息。")
                status, mode, error = str(result.get("status") or "adapter_pending"), str(result.get("mode") or _default_status(channel)), _error_summary(result.get("error"))
            except Exception as exc:
                status, mode, error = "failed", _default_status(channel), _error_summary(exc)
        delivery = FitnessNotificationDelivery(user_id=uid, reminder_id=0, occurrence_key=occurrence, channel=channel, status=status, mode=mode, attempts=1, payload_hash=digest, message_length=length, last_error=error, sent_at=now() if status == "sent" else None)
        session.add(delivery)
        session.flush()
        result = _delivery_dict(delivery)
        if config_row:
            config_row.last_test_at = now()
            config_row.last_error = error
    _audit(uid, "fitness.notification.channel.test", channel=channel, delivery_id=result["id"])
    return {"channel": channel, "sent": result["status"] == "sent", "status": result["status"], "mode": result["mode"], "delivery": result, "message": "测试已完成；当前渠道未连接，未发送" if result["status"] != "sent" else "真实发送成功"}


def channel_status() -> dict[str, Any]:
    return {
        "channels": [
            {"channel": channel, "status": _default_status(channel), "mode": _default_status(channel), "configured": channel == "in_app"}
            for channel in CHANNELS
        ],
        "disclaimer": "外部渠道未连接时只会返回 manual/mock 或 adapter_pending，不会声称已发送。",
    }

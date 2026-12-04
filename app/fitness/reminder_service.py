"""User-isolated in-app fitness reminders with idempotent delivery."""
from __future__ import annotations

import json
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal
from app.agent.proactive import store as proactive_store

from .reminder_models import FitnessReminder, FitnessReminderSettings, now

DEFAULT_SETTINGS = {
    "enabled": True,
    "frequency": "daily",
    "timezone": "Asia/Shanghai",
    "quiet_start": "22:00",
    "quiet_end": "07:00",
    "channels": ["in_app"],
    "mode": "manual/mock",
}
STATUSES = {"pending", "notifying", "notified", "completed", "skipped", "cancelled", "failed"}


def _uid(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        raise ValueError("user_id required")
    return value


def _audit(uid: str, action: str, reminder_id: int | None = None) -> None:
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id=f"fitness-reminder:{action}",
            user_id=uid,
            intent="fitness_reminder",
            tool=action,
            params={"reminder_id": str(reminder_id or "")},
            result_summary="reminder operation completed",
        )
    except Exception:
        return


def _settings_dict(row: FitnessReminderSettings | None) -> dict[str, Any]:
    if row is None:
        return dict(DEFAULT_SETTINGS)
    try:
        channels = json.loads(row.channels_json or "[]")
    except json.JSONDecodeError:
        channels = ["in_app"]
    return {
        "user_id": row.user_id,
        "enabled": bool(row.enabled),
        "frequency": row.frequency,
        "timezone": row.timezone,
        "quiet_start": row.quiet_start,
        "quiet_end": row.quiet_end,
        "channels": channels if isinstance(channels, list) else ["in_app"],
        "mode": "manual/mock",
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _reminder_dict(row: FitnessReminder) -> dict[str, Any]:
    try:
        source = json.loads(row.source_json or "{}")
    except json.JSONDecodeError:
        source = {}
    return {
        "id": row.id,
        "user_id": row.user_id,
        "reminder_type": row.reminder_type,
        "title": row.title,
        "body": row.body,
        "due_at": row.due_at.isoformat() if row.due_at else None,
        "period_key": row.period_key,
        "idempotency_key": row.idempotency_key,
        "channel": row.channel,
        "source": source,
        "status": row.status,
        "attempts": row.attempts,
        "max_attempts": row.max_attempts,
        "last_error": row.last_error or None,
        "notified_at": row.notified_at.isoformat() if row.notified_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def get_settings(uid: str) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        return _settings_dict(session.get(FitnessReminderSettings, uid))


def update_settings(uid: str, patch: dict[str, Any]) -> dict[str, Any]:
    uid = _uid(uid)
    allowed = {"enabled", "frequency", "timezone", "quiet_start", "quiet_end", "channels"}
    if set(patch) - allowed:
        raise ValueError("包含不支持的提醒设置字段")
    data = dict(DEFAULT_SETTINGS)
    data.update(get_settings(uid))
    data.update({key: value for key, value in patch.items() if value is not None})
    if data["frequency"] not in {"daily", "weekly", "per_event"}:
        raise ValueError("提醒频率无效")
    try:
        ZoneInfo(str(data["timezone"]))
    except Exception:
        raise ValueError("时区无效") from None
    for key in ("quiet_start", "quiet_end"):
        value = str(data.get(key) or "")
        try:
            hour, minute = (int(item) for item in value.split(":", 1))
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("静默时段必须使用 HH:MM 格式") from None
        data[key] = f"{hour:02d}:{minute:02d}"
    channels = data.get("channels") or ["in_app"]
    allowed_channels = {"in_app", "email", "imessage", "sms", "push", "feishu", "wechat"}
    if not isinstance(channels, list) or not channels or any(str(item) not in allowed_channels for item in channels):
        raise ValueError("渠道只能是 in_app、email、imessage、sms、push、feishu 或 wechat")
    channels = list(dict.fromkeys(str(item) for item in channels))
    with SessionLocal() as session, session.begin():
        row = session.get(FitnessReminderSettings, uid)
        if row is None:
            row = FitnessReminderSettings(user_id=uid)
            session.add(row)
        row.enabled = bool(data["enabled"])
        row.frequency = str(data["frequency"])
        row.timezone = str(data["timezone"])
        row.quiet_start = data["quiet_start"]
        row.quiet_end = data["quiet_end"]
        row.channels_json = json.dumps(channels, ensure_ascii=False)
        session.flush()
        result = _settings_dict(row)
    _audit(uid, "fitness.reminder.settings", None)
    return result


def create_reminder(uid: str, payload) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    due_at = payload.due_at
    if due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=timezone.utc)
    due_at = due_at.astimezone(timezone.utc)
    source = payload.source if isinstance(payload.source, dict) else {}
    with SessionLocal() as session, session.begin():
        existing = session.scalar(
            select(FitnessReminder).where(
                FitnessReminder.user_id == uid,
                FitnessReminder.idempotency_key == payload.idempotency_key,
            )
        )
        if existing:
            return _reminder_dict(existing), False
        if payload.period_key:
            existing = session.scalar(
                select(FitnessReminder).where(
                    FitnessReminder.user_id == uid,
                    FitnessReminder.reminder_type == payload.reminder_type,
                    FitnessReminder.period_key == payload.period_key,
                    FitnessReminder.status != "cancelled",
                )
            )
            if existing:
                return _reminder_dict(existing), False
        row = FitnessReminder(
            user_id=uid,
            reminder_type=payload.reminder_type,
            title=payload.title,
            body=payload.body,
            due_at=due_at,
            period_key=payload.period_key,
            idempotency_key=payload.idempotency_key,
            channel=payload.channel,
            source_json=json.dumps(source, ensure_ascii=False)[:8000],
        )
        session.add(row)
        session.flush()
        result = _reminder_dict(row)
    _audit(uid, "fitness.reminder.create", result["id"])
    return result, True


def list_reminders(uid: str, *, status: str | None = None, date_from=None, date_to=None) -> list[dict[str, Any]]:
    uid = _uid(uid)
    if status is not None and status not in STATUSES:
        raise ValueError("提醒状态无效")
    db.init_db()
    with SessionLocal() as session:
        query = select(FitnessReminder).where(FitnessReminder.user_id == uid)
        if status:
            query = query.where(FitnessReminder.status == status)
        if date_from is not None:
            query = query.where(FitnessReminder.due_at >= date_from)
        if date_to is not None:
            query = query.where(FitnessReminder.due_at <= date_to)
        rows = session.scalars(query.order_by(FitnessReminder.due_at.desc(), FitnessReminder.id.desc()).limit(200)).all()
        return [_reminder_dict(row) for row in rows]


def get_reminder(uid: str, reminder_id: int) -> FitnessReminder:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(FitnessReminder).where(FitnessReminder.id == reminder_id, FitnessReminder.user_id == uid))
        if row is None:
            raise NotFound()
        return _reminder_dict(row)


def cancel_reminder(uid: str, reminder_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessReminder).where(FitnessReminder.id == reminder_id, FitnessReminder.user_id == uid))
        if row is None:
            raise NotFound()
        if row.status in {"completed", "skipped"}:
            raise ValueError("已完成的提醒不能取消")
        row.status = "cancelled"
        row.updated_at = now()
        result = _reminder_dict(row)
    # Remove the corresponding in-app inbox item as part of cancellation.
    try:
        for item in proactive_store.list_pending(uid, status=""):
            if int((item.get("payload") or {}).get("reminder_id") or 0) == reminder_id:
                proactive_store.mark_item(item["id"], status="dismissed")
    except Exception:
        pass
    try:
        from . import notification_service

        notification_service.cancel_for_reminder(uid, reminder_id)
    except Exception:
        pass
    _audit(uid, "fitness.reminder.cancel", reminder_id)
    return result


def update_status(uid: str, reminder_id: int, status: str) -> dict[str, Any]:
    uid = _uid(uid)
    if status not in {"completed", "skipped"}:
        raise ValueError("只支持完成或跳过提醒")
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessReminder).where(FitnessReminder.id == reminder_id, FitnessReminder.user_id == uid))
        if row is None:
            raise NotFound()
        if row.status == "cancelled":
            raise ValueError("已取消的提醒不能更新")
        row.status = status
        row.updated_at = now()
        result = _reminder_dict(row)
    _audit(uid, "fitness.reminder.status", reminder_id)
    return result


def retry_reminder(uid: str, reminder_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessReminder).where(FitnessReminder.id == reminder_id, FitnessReminder.user_id == uid))
        if row is None:
            raise NotFound()
        if row.status != "failed":
            raise ValueError("只有失败的提醒可以重试")
        if row.attempts >= row.max_attempts:
            raise ValueError("已达到最大重试次数")
        row.status = "pending"
        row.last_error = ""
        row.due_at = now()
        row.updated_at = now()
        result = _reminder_dict(row)
    _audit(uid, "fitness.reminder.retry", reminder_id)
    return result


def _quiet(settings: dict[str, Any], instant: datetime) -> bool:
    try:
        local = instant.astimezone(ZoneInfo(settings["timezone"]))
        current = local.time()
        start_h, start_m = (int(item) for item in settings["quiet_start"].split(":"))
        end_h, end_m = (int(item) for item in settings["quiet_end"].split(":"))
        start, end = time(start_h, start_m), time(end_h, end_m)
        return current >= start or current < end if start > end else start <= current < end
    except Exception:
        return False


def ensure_standard_reminders(uid: str, *, at: datetime | None = None) -> list[dict[str, Any]]:
    """Create at-most-once reminders for active fitness tasks.

    This is deliberately conservative: it only creates a reminder when an
    active plan/target exists and no completed record exists for the local day.
    The generated rows remain in-app and can be dismissed without any
    external delivery.
    """
    uid = _uid(uid)
    instant = at or now()
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    settings = get_settings(uid)
    if not settings["enabled"]:
        return []
    local = instant.astimezone(ZoneInfo(settings["timezone"]))
    local_day = local.date()
    created: list[dict[str, Any]] = []
    try:
        from .nutrition_models import MealLog, NutritionTarget
        from .workout_models import WorkoutPlan, WorkoutSession

        with SessionLocal() as session:
            day_start = datetime.combine(local_day, time.min, tzinfo=local.tzinfo).astimezone(timezone.utc)
            day_end = datetime.combine(local_day, time.max, tzinfo=local.tzinfo).astimezone(timezone.utc)
            active_plan = session.scalar(select(WorkoutPlan).where(WorkoutPlan.user_id == uid, WorkoutPlan.status == "active").order_by(WorkoutPlan.id.desc()))
            workout_done = session.scalar(select(WorkoutSession.id).where(WorkoutSession.user_id == uid, WorkoutSession.status == "completed", WorkoutSession.started_at >= day_start, WorkoutSession.started_at < day_end).limit(1))
            target = session.scalar(select(NutritionTarget).where(NutritionTarget.user_id == uid, NutritionTarget.status == "active").order_by(NutritionTarget.version.desc()))
            meal_done = session.scalar(select(MealLog.id).where(MealLog.user_id == uid, MealLog.log_date == local_day, MealLog.completed.is_(True)).limit(1))
            overdue_id = session.scalar(select(FitnessReminder.id).where(FitnessReminder.user_id == uid, FitnessReminder.status.in_(["pending", "notified"]), FitnessReminder.due_at < day_start).limit(1))
        frequency = settings.get("frequency", "daily")
        if frequency == "daily" and active_plan is not None and workout_done is None:
            payload = type("ReminderPayload", (), {
                "reminder_type": "workout", "title": "完成今日训练", "body": "训练计划中还有今日训练，完成后记得记录训练会话。", "due_at": instant, "period_key": f"workout:{local_day.isoformat()}", "idempotency_key": f"fitness-workout:{uid}:{local_day.isoformat()}", "channel": "in_app", "source": {"plan_id": active_plan.id},
            })()
            row, _ = create_reminder(uid, payload)
            created.append(row)
        if frequency == "daily" and target is not None and meal_done is None:
            payload = type("ReminderPayload", (), {
                "reminder_type": "nutrition", "title": "完成今日饮食打卡", "body": "今天还没有饮食打卡，记录实际摄入后再查看日汇总。", "due_at": instant, "period_key": f"nutrition:{local_day.isoformat()}", "idempotency_key": f"fitness-nutrition:{uid}:{local_day.isoformat()}", "channel": "in_app", "source": {"target_id": target.id},
            })()
            row, _ = create_reminder(uid, payload)
            created.append(row)
        if frequency in {"daily", "weekly"} and local.weekday() == 6:
            payload = type("ReminderPayload", (), {
                "reminder_type": "weekly_review", "title": "查看本周复盘", "body": "查看训练、饮食和身体指标趋势，安排下周计划。", "due_at": instant, "period_key": f"weekly-review:{local.isocalendar().year}-W{local.isocalendar().week}", "idempotency_key": f"fitness-review:{uid}:{local.isocalendar().year}-W{local.isocalendar().week}", "channel": "in_app", "source": {"week": local.isocalendar().week},
            })()
            row, _ = create_reminder(uid, payload)
            created.append(row)
        if frequency != "per_event" and overdue_id is not None:
            payload = type("ReminderPayload", (), {
                "reminder_type": "incomplete_task", "title": "还有未完成的健身任务", "body": "检查训练或饮食待办，完成后再标记提醒。", "due_at": instant, "period_key": f"incomplete:{local_day.isoformat()}", "idempotency_key": f"fitness-incomplete:{uid}:{local_day.isoformat()}", "channel": "in_app", "source": {"reminder_id": overdue_id},
            })()
            row, _ = create_reminder(uid, payload)
            created.append(row)
    except Exception:
        # Reminder generation is best effort and must never block core fitness APIs.
        return created
    return created


def process_due(uid: str, *, at: datetime | None = None) -> dict[str, Any]:
    uid = _uid(uid)
    instant = at or now()
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    settings = get_settings(uid)
    if not settings["enabled"]:
        return {"processed": 0, "skipped": 0, "reason": "disabled", "mode": "manual/mock"}
    if _quiet(settings, instant):
        return {"processed": 0, "skipped": 0, "reason": "quiet_hours", "mode": "manual/mock"}
    generated = ensure_standard_reminders(uid, at=instant)
    db.init_db()
    with SessionLocal() as session:
        rows = session.scalars(
            select(FitnessReminder).where(
                FitnessReminder.user_id == uid,
                FitnessReminder.status == "pending",
                FitnessReminder.due_at <= instant.astimezone(timezone.utc),
            ).order_by(FitnessReminder.due_at, FitnessReminder.id).limit(50)
        ).all()
        ids = [row.id for row in rows]
        for row in rows:
            row.status = "notifying"
            row.attempts += 1
            row.updated_at = now()
        session.commit()
    processed = 0
    failed = 0
    for reminder_id in ids:
        try:
            row_data = get_reminder(uid, reminder_id)
            existing = [
                item for item in proactive_store.list_pending(uid, status="")
                if int((item.get("payload") or {}).get("reminder_id") or 0) == reminder_id
            ]
            if not existing:
                proactive_store.create_item(
                    uid,
                    f"fitness_{row_data['reminder_type']}",
                    title=row_data["title"],
                    body=row_data["body"],
                    payload={"reminder_id": reminder_id, "reminder_type": row_data["reminder_type"]},
                    period_key=f"fitness-reminder:{reminder_id}:{row_data['period_key'] or row_data['idempotency_key']}",
                )
            # Keep the existing in-app inbox behavior and add a redacted
            # per-channel delivery ledger. External adapters report
            # adapter_pending until a real provider is configured.
            try:
                from . import notification_service

                notification_service.dispatch_reminder(
                    uid,
                    row_data,
                    channels=get_settings(uid).get("channels") or ["in_app"],
                    at=instant,
                    quiet_settings={
                        "timezone": settings.get("timezone"),
                        "quiet_start": settings.get("quiet_start"),
                        "quiet_end": settings.get("quiet_end"),
                    },
                )
            except Exception:
                pass
            with SessionLocal() as session, session.begin():
                row = session.scalar(select(FitnessReminder).where(FitnessReminder.id == reminder_id, FitnessReminder.user_id == uid))
                if row:
                    row.status, row.notified_at, row.last_error, row.updated_at = "notified", now(), "", now()
            processed += 1
        except Exception:
            with SessionLocal() as session, session.begin():
                row = session.scalar(select(FitnessReminder).where(FitnessReminder.id == reminder_id, FitnessReminder.user_id == uid))
                if row:
                    row.status = "failed" if row.attempts >= row.max_attempts else "pending"
                    row.last_error = "应用内提醒生成失败，请稍后重试"
                    row.updated_at = now()
            failed += 1
    return {"processed": processed, "failed": failed, "skipped": 0, "generated": len(generated), "mode": "manual/mock"}


def list_todos(uid: str) -> dict[str, Any]:
    uid = _uid(uid)
    # Materialize the conservative, in-app fitness reminders when the user
    # opens the workspace. Creation is idempotent by period key, so refreshes
    # cannot duplicate reminders.
    generated = ensure_standard_reminders(uid)
    reminders = list_reminders(uid)
    active = [row for row in reminders if row["status"] in {"pending", "notifying", "notified", "failed"}]
    return {"todos": active, "count": len(active), "generated": len(generated), "mode": "manual/mock"}

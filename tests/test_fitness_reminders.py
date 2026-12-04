from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.fitness import reminder_service as service
from app.fitness.reminder_schemas import ReminderCreate
from app.agent.proactive import store
from app.data_access import NotFound


def payload(*, user: str = "", key: str | None = None, due_at: datetime | None = None):
    return ReminderCreate(
        reminder_type="workout",
        title="开始今日训练",
        body="完成热身后记录训练组数。",
        due_at=due_at or (datetime.now(timezone.utc) - timedelta(minutes=1)),
        period_key=f"workout:{uuid4().hex}",
        idempotency_key=key or f"reminder:{uuid4().hex}",
        source={"source": "test"},
    )


def test_settings_default_update_and_quiet_hours(uid):
    default = service.get_settings(uid)
    assert default["channels"] == ["in_app"]
    assert default["mode"] == "manual/mock"
    updated = service.update_settings(uid, {"enabled": False, "timezone": "UTC", "quiet_start": "20:00", "quiet_end": "08:00", "channels": ["in_app", "feishu"]})
    assert updated["enabled"] is False
    assert updated["timezone"] == "UTC"
    assert updated["channels"] == ["in_app", "feishu"]


def test_create_is_idempotent_and_user_isolated(uid):
    key = f"same:{uuid4().hex}"
    first, created = service.create_reminder(uid, payload(key=key))
    replay, created_again = service.create_reminder(uid, payload(key=key))
    assert created is True and created_again is False
    assert replay["id"] == first["id"]
    other = f"other-{uuid4().hex}"
    try:
        service.get_reminder(other, first["id"])
    except NotFound:
        pass
    else:
        raise AssertionError("foreign reminder was visible")


def test_tick_creates_one_in_app_item_and_does_not_duplicate(uid):
    service.update_settings(uid, {"quiet_start": "00:00", "quiet_end": "00:00"})
    row, _ = service.create_reminder(uid, payload())
    result = service.process_due(uid)
    assert result["processed"] == 1
    listed = service.get_reminder(uid, row["id"])
    assert listed["status"] == "notified"
    items = [item for item in store.list_pending(uid, status="") if item["payload"].get("reminder_id") == row["id"]]
    assert len(items) == 1
    second = service.process_due(uid)
    assert second["processed"] == 0
    items_after = [item for item in store.list_pending(uid, status="") if item["payload"].get("reminder_id") == row["id"]]
    assert len(items_after) == 1


def test_cancel_status_retry_and_foreign_access(uid):
    row, _ = service.create_reminder(uid, payload())
    skipped = service.update_status(uid, row["id"], "skipped")
    assert skipped["status"] == "skipped"
    try:
        service.cancel_reminder(uid, row["id"])
    except ValueError:
        pass
    else:
        raise AssertionError("completed reminder should not be cancelled")

    failed, _ = service.create_reminder(uid, payload())
    from app.fitness.reminder_models import FitnessReminder
    from app.data_access.session import SessionLocal

    with SessionLocal() as session, session.begin():
        db_row = session.get(FitnessReminder, failed["id"])
        db_row.status = "failed"
        db_row.attempts = 1
    retried = service.retry_reminder(uid, failed["id"])
    assert retried["status"] == "pending"
    try:
        service.cancel_reminder(f"foreign-{uuid4().hex}", failed["id"])
    except NotFound:
        pass
    else:
        raise AssertionError("foreign reminder was mutable")


def test_http_reminder_flow_and_cross_user_access(client, auth):
    owner = f"reminder-owner-{uuid4().hex}"
    other = f"reminder-other-{uuid4().hex}"
    headers = auth(owner)
    settings = client.patch("/api/fitness/reminders/settings", json={"enabled": True, "quiet_start": "23:00", "quiet_end": "06:00"}, headers=headers)
    assert settings.status_code == 200, settings.text
    body = {
        "reminder_type": "nutrition",
        "title": "记录午餐",
        "body": "完成午餐打卡。",
        "due_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        "period_key": f"nutrition:{uuid4().hex}",
        "idempotency_key": f"http:{uuid4().hex}",
    }
    created = client.post("/api/fitness/reminders", json=body, headers=headers)
    assert created.status_code == 201, created.text
    reminder_id = created.json()["data"]["reminder"]["id"]
    replay = client.post("/api/fitness/reminders", json=body, headers=headers)
    assert replay.status_code == 200
    assert replay.json()["data"]["idempotent_replay"] is True
    assert client.get("/api/fitness/reminders/todos", headers=auth(other)).json()["data"]["count"] == 0
    assert client.post(f"/api/fitness/reminders/{reminder_id}/cancel", headers=auth(other)).status_code == 404
    tick = client.post("/api/fitness/reminders/tick", headers=headers)
    assert tick.status_code == 200
    assert client.post(f"/api/fitness/reminders/{reminder_id}/status", json={"status": "completed"}, headers=headers).status_code == 200

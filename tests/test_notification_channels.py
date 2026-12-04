from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.agent.proactive import store
from app.fitness import notification_service as notifications
from app.fitness import reminder_service
from app.fitness.reminder_schemas import ReminderCreate
from app.data_access import NotFound


def _payload(key: str | None = None) -> ReminderCreate:
    return ReminderCreate(
        reminder_type="workout",
        title="完成训练",
        body="不要把健康隐私写入通知渠道。",
        due_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        period_key=f"notify:{uuid4().hex}",
        idempotency_key=key or f"notify:{uuid4().hex}",
        channel="in_app",
    )


def test_channel_status_and_external_test_never_claims_sent(uid):
    rows = notifications.list_channels(uid)
    assert {row["channel"] for row in rows} >= {"in_app", "email", "imessage", "sms", "push"}
    external = notifications.update_channel(uid, "email", {"authorized": True, "enabled": True})
    assert external["status"] == "adapter_pending"
    result = notifications.test_channel(uid, "email", f"test:{uuid4().hex}")
    assert result["sent"] is False
    assert result["status"] == "adapter_pending"
    assert "未发送" in result["message"]
    assert "body" not in result["delivery"]


def test_delivery_idempotency_cancel_and_retry_are_user_scoped(uid):
    reminder_service.update_settings(uid, {"quiet_start": "00:00", "quiet_end": "00:00", "channels": ["in_app", "push"]})
    row, _ = reminder_service.create_reminder(uid, _payload())
    result = reminder_service.process_due(uid)
    assert result["processed"] == 1
    deliveries = notifications.list_deliveries(uid, reminder_id=row["id"])
    assert {item["channel"] for item in deliveries} == {"in_app", "push"}
    assert {item["status"] for item in deliveries} == {"mock", "adapter_pending"}
    assert all("body" not in item and "api_key" not in str(item).lower() for item in deliveries)
    # The reminder is no longer pending, so another tick cannot duplicate its
    # per-channel occurrence rows.
    reminder_service.process_due(uid)
    assert len(notifications.list_deliveries(uid, reminder_id=row["id"])) == 2
    reminder_service.cancel_reminder(uid, row["id"])
    external = [item for item in notifications.list_deliveries(uid, reminder_id=row["id"]) if item["channel"] == "push"][0]
    assert external["status"] == "cancelled"
    try:
        notifications.retry_delivery(f"other-{uuid4().hex}", external["id"])
    except NotFound:
        pass
    else:
        raise AssertionError("foreign delivery was mutable")


def test_http_channel_pause_resume_and_test(client, auth):
    uid = f"notify-http-{uuid4().hex}"
    headers = auth(uid)
    channels = client.get("/api/fitness/notifications/channels", headers=headers)
    assert channels.status_code == 200, channels.text
    paused = client.post("/api/fitness/notifications/channels/push/pause", headers=headers)
    assert paused.status_code == 200
    assert paused.json()["data"]["channel"]["paused"] is True
    resumed = client.post("/api/fitness/notifications/channels/push/resume", headers=headers)
    assert resumed.status_code == 200
    tested = client.post(
        "/api/fitness/notifications/channels/push/test",
        json={"idempotency_key": f"http-test:{uuid4().hex}"},
        headers=headers,
    )
    assert tested.status_code == 200
    assert tested.json()["data"]["sent"] is False
    assert client.get("/api/fitness/notifications/channels", headers=auth(f"other-{uuid4().hex}")).json()["data"]["channels"]


def test_provider_failure_is_redacted_and_recorded(monkeypatch, uid):
    class BrokenProvider:
        def send(self, *, title, body):
            raise RuntimeError("authorization=super-secret-token")

    monkeypatch.setattr(notifications, "provider_for", lambda channel: BrokenProvider())
    result = notifications.test_channel(uid, "email", f"failure:{uuid4().hex}")
    assert result["sent"] is False
    assert result["status"] == "failed"
    assert "super-secret-token" not in str(result)

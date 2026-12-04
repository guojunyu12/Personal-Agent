"""Authenticated fitness reminder and in-app todo APIs."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError

from app.auth import require_user
from app.data_access import NotFound, user_scope
from app.models import ApiResponse

from . import reminder_service as service
from . import notification_service
from .reminder_schemas import (
    NotificationChannelPatch,
    NotificationTestRequest,
    ReminderCreate,
    ReminderSettingsPatch,
    ReminderStatusPatch,
)

router = APIRouter(prefix="/api/fitness/reminders", tags=["fitness-reminders"])
notification_router = APIRouter(prefix="/api/fitness/notifications", tags=["fitness-notifications"])


def _run(uid: str, fn, *args, **kwargs):
    with user_scope(uid):
        return fn(*args, **kwargs)


def _nf() -> HTTPException:
    return HTTPException(404, detail={"code": "not_found", "message": "没有找到这条提醒"})


@router.get("/settings")
def settings(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_reminder_settings", data={"settings": _run(uid, service.get_settings, uid)})


@router.patch("/settings")
def update_settings(body: ReminderSettingsPatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.update_settings, uid, body.model_dump(exclude_none=True, exclude={"user_id"}))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_reminder_settings", data={"settings": result})


@router.post("/tick")
def tick(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_reminder_tick", data=_run(uid, service.process_due, uid))


@router.get("/todos")
def todos(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_reminder_todos", data=_run(uid, service.list_todos, uid))


@router.get("")
def reminders(
    reminder_status: str | None = Query(default=None, alias="status"),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    uid: str = Depends(require_user),
) -> ApiResponse:
    try:
        rows = _run(uid, service.list_reminders, uid, status=reminder_status, date_from=date_from, date_to=date_to)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_reminders", data={"reminders": rows})


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: ReminderCreate, response: Response, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result, created = _run(uid, service.create_reminder, uid, body)
    except (ValueError, IntegrityError) as exc:
        raise HTTPException(422 if isinstance(exc, ValueError) else 409, str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiResponse(status="fitness_reminder", data={"reminder": result, "idempotent_replay": not created})


@router.get("/{reminder_id}")
def detail(reminder_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.get_reminder, uid, reminder_id)
    except NotFound as exc:
        raise _nf() from exc
    return ApiResponse(status="fitness_reminder", data={"reminder": result})


@router.post("/{reminder_id}/cancel")
def cancel(reminder_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.cancel_reminder, uid, reminder_id)
    except NotFound as exc:
        raise _nf() from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return ApiResponse(status="fitness_reminder_cancelled", data={"reminder": result})


@router.post("/{reminder_id}/status")
def update_status(reminder_id: int, body: ReminderStatusPatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.update_status, uid, reminder_id, body.status)
    except NotFound as exc:
        raise _nf() from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return ApiResponse(status="fitness_reminder_status", data={"reminder": result})


@router.post("/{reminder_id}/retry")
def retry(reminder_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, service.retry_reminder, uid, reminder_id)
    except NotFound as exc:
        raise _nf() from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return ApiResponse(status="fitness_reminder_retry", data={"reminder": result})


@notification_router.get("/status")
def notification_status(uid: str = Depends(require_user)) -> ApiResponse:
    # Keep the capability disclaimer while returning this user's redacted
    # authorization/pause state. No credentials or message payloads are
    # included in either view.
    data = notification_service.channel_status()
    data["channels"] = _run(uid, notification_service.list_channels, uid)
    return ApiResponse(status="fitness_notification_status", data=data)


@notification_router.get("/channels")
def channels(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_notification_channels", data={"channels": _run(uid, notification_service.list_channels, uid)})


@notification_router.get("/channels/{channel}")
def channel_detail(channel: str, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, notification_service.get_channel, uid, channel)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_notification_channel", data={"channel": result})


@notification_router.patch("/channels/{channel}")
def channel_update(channel: str, body: NotificationChannelPatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, notification_service.update_channel, uid, channel, body.model_dump(exclude_none=True, exclude={"user_id"}))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_notification_channel", data={"channel": result})


@notification_router.post("/channels/{channel}/pause")
def channel_pause(channel: str, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, notification_service.pause_channel, uid, channel)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_notification_channel", data={"channel": result})


@notification_router.post("/channels/{channel}/resume")
def channel_resume(channel: str, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, notification_service.resume_channel, uid, channel)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_notification_channel", data={"channel": result})


@notification_router.post("/channels/{channel}/test")
def channel_test(channel: str, body: NotificationTestRequest, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, notification_service.test_channel, uid, channel, body.idempotency_key)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_notification_channel_test", data=result)


@notification_router.get("/deliveries")
def deliveries(reminder_id: int | None = Query(default=None), channel: str | None = Query(default=None), uid: str = Depends(require_user)) -> ApiResponse:
    try:
        rows = _run(uid, notification_service.list_deliveries, uid, reminder_id=reminder_id, channel=channel)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_notification_deliveries", data={"deliveries": rows})


@notification_router.post("/deliveries/{delivery_id}/retry")
def delivery_retry(delivery_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run(uid, notification_service.retry_delivery, uid, delivery_id)
    except NotFound as exc:
        raise _nf() from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return ApiResponse(status="fitness_notification_delivery_retry", data={"delivery": result})

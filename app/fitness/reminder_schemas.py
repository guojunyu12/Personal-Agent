"""Pydantic contracts for the fitness reminder inbox."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator


ReminderType = Literal["workout", "nutrition", "weekly_review", "incomplete_task"]
ReminderStatus = Literal["completed", "skipped"]
Frequency = Literal["daily", "weekly", "per_event"]
NotificationChannel = Literal["in_app", "email", "imessage", "sms", "push", "feishu", "wechat"]


def _text(value: Any, *, max_length: int, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError("内容必须是字符串")
    value = value.strip()
    if required and not value:
        raise ValueError("内容不能为空")
    if len(value) > max_length:
        raise ValueError(f"内容不能超过 {max_length} 个字符")
    return value


def _clock(value: Any) -> str:
    value = _text(value, max_length=5, required=True)
    try:
        hour, minute = (int(item) for item in value.split(":", 1))
    except (ValueError, TypeError):
        raise ValueError("静默时段必须使用 HH:MM 格式") from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("静默时段必须使用 HH:MM 格式")
    return f"{hour:02d}:{minute:02d}"


class ReminderSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    frequency: Frequency | None = None
    timezone: str | None = Field(default=None, max_length=64)
    quiet_start: str | None = None
    quiet_end: str | None = None
    channels: list[str] | None = Field(default=None, max_length=4)
    user_id: str = ""

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = _text(value, max_length=64, required=True)
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError:
            raise ValueError("时区无效") from None
        return value

    @field_validator("quiet_start", "quiet_end")
    @classmethod
    def valid_clock(cls, value: str | None) -> str | None:
        return None if value is None else _clock(value)

    @field_validator("channels")
    @classmethod
    def valid_channels(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        allowed = {"in_app", "email", "imessage", "sms", "push", "feishu", "wechat"}
        cleaned = [_text(item, max_length=32, required=True) for item in value]
        if not cleaned or any(item not in allowed for item in cleaned):
            raise ValueError("渠道只能是 in_app、email、imessage、sms、push、feishu 或 wechat")
        return list(dict.fromkeys(cleaned))


class ReminderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reminder_type: ReminderType
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(default="", max_length=4000)
    due_at: datetime
    period_key: str = Field(default="", max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=128)
    channel: NotificationChannel = "in_app"
    source: dict[str, Any] = Field(default_factory=dict)
    user_id: str = ""

    @field_validator("title", "body", "period_key", "idempotency_key")
    @classmethod
    def clean_text(cls, value: str, info):
        return _text(value, max_length=4000 if info.field_name == "body" else 256, required=info.field_name in {"title", "idempotency_key"})


class ReminderStatusPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ReminderStatus
    user_id: str = ""


class NotificationChannelPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    authorized: bool | None = None
    enabled: bool | None = None
    paused: bool | None = None
    timezone: str | None = Field(default=None, max_length=64)
    quiet_start: str | None = None
    quiet_end: str | None = None
    provider_ref: str | None = Field(default=None, max_length=128)
    user_id: str = ""

    @field_validator("timezone")
    @classmethod
    def valid_channel_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = _text(value, max_length=64, required=True)
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError:
            raise ValueError("时区无效") from None
        return value

    @field_validator("quiet_start", "quiet_end")
    @classmethod
    def valid_channel_clock(cls, value: str | None) -> str | None:
        return None if value is None else _clock(value)


class NotificationTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=128)
    user_id: str = ""

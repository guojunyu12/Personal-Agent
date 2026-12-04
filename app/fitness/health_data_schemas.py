"""Contracts for normalized health-device data ingestion."""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


HealthDataType = Literal[
    "weight_kg", "body_fat_pct", "waist_cm", "hip_cm", "chest_cm",
    "arm_cm", "thigh_cm", "calf_cm", "steps", "heart_rate_bpm",
    "sleep_minutes", "activity_calories",
]
HealthProvider = Literal["manual", "mock", "csv", "json", "apple_health", "smart_scale", "other"]
ImportFormat = Literal["csv", "json"]
ConnectionProvider = Literal["manual", "mock", "csv", "json", "apple_health", "smart_scale"]

DEFAULT_UNITS = {
    "weight_kg": "kg", "body_fat_pct": "%", "waist_cm": "cm", "hip_cm": "cm",
    "chest_cm": "cm", "arm_cm": "cm", "thigh_cm": "cm", "calf_cm": "cm",
    "steps": "count", "heart_rate_bpm": "bpm", "sleep_minutes": "min",
    "activity_calories": "kcal",
}


def _finite(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("value 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("value 必须是有限数字") from exc
    if not math.isfinite(number):
        raise ValueError("value 必须是有限数字")
    if number < 0:
        raise ValueError("value 不能为负数")
    return number


def _clean(value: Any, *, max_length: int, default: str = "") -> str:
    text = default if value is None else str(value).strip()
    if "\x00" in text:
        raise ValueError("文本不能包含控制字符")
    if len(text) > max_length:
        raise ValueError(f"文本不能超过 {max_length} 个字符")
    return text


class HealthDataRecordCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_id: str = ""
    provider: HealthProvider = "manual"
    device_id: str = "manual"
    data_type: HealthDataType
    observed_at: datetime
    value: float
    unit: str | None = None
    source_ref: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator("device_id", "source_ref", mode="before")
    @classmethod
    def clean_text(cls, value: Any, info):
        return _clean(value, max_length=256 if info.field_name == "source_ref" else 128, default="manual" if info.field_name == "device_id" else "")

    @field_validator("value", mode="before")
    @classmethod
    def validate_value(cls, value: Any) -> float:
        return _finite(value)

    @field_validator("unit", mode="before")
    @classmethod
    def clean_unit(cls, value: Any) -> str | None:
        if value is None or str(value).strip() == "":
            return None
        return _clean(value, max_length=32)

    @field_validator("observed_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def default_unit(self):
        if not self.unit:
            self.unit = DEFAULT_UNITS[self.data_type]
        return self


class HealthDataImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_id: str = ""
    provider: HealthProvider = "manual"
    device_id: str = "manual"
    format: ImportFormat
    content: str = Field(min_length=1, max_length=2_000_000)
    source_ref: str = ""
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator("device_id", "source_ref", mode="before")
    @classmethod
    def clean_text(cls, value: Any, info):
        return _clean(value, max_length=256 if info.field_name == "source_ref" else 128, default="manual" if info.field_name == "device_id" else "")


class HealthConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_id: str = ""
    provider: ConnectionProvider
    device_id: str = Field(min_length=1, max_length=128)
    display_name: str = Field(default="", max_length=128)
    settings: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator("device_id", "display_name", mode="before")
    @classmethod
    def clean_connection_text(cls, value: Any, info):
        return _clean(value, max_length=128, default="" if info.field_name == "display_name" else "")


class HealthConnectionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_id: str = ""
    display_name: str | None = Field(default=None, max_length=128)
    settings: dict[str, Any] | None = None
    enabled: bool | None = None


class HealthSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_id: str = ""
    format: ImportFormat
    content: str = Field(min_length=1, max_length=2_000_000)
    source_ref: str = ""
    idempotency_key: str = Field(min_length=1, max_length=160)

    @field_validator("source_ref", mode="before")
    @classmethod
    def clean_source(cls, value: Any):
        return _clean(value, max_length=256)


class HealthSyncRetryRequest(HealthSyncRequest):
    """Retry re-submits content; the server never stores raw import payloads."""


class HealthConnectionConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    confirm: bool = False


class HealthDataRangeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: datetime | None = None
    end: datetime | None = None
    data_type: HealthDataType | None = None
    provider: str | None = Field(default=None, max_length=64)
    include_revoked: bool = False

    @model_validator(mode="after")
    def ordered(self):
        if self.start and self.end and self.end < self.start:
            raise ValueError("end 不能早于 start")
        return self


class HealthDataConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # SessionIdentityMiddleware injects the authenticated owner into every
    # mutating JSON body; handlers ignore this field and never trust a caller
    # supplied identity.
    user_id: str = ""
    confirm: bool = False

"""Pydantic contracts for P0-1 fitness profile APIs."""

from __future__ import annotations

from datetime import date
import math
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator


GoalType = Literal["fat_loss", "muscle_gain", "strength", "fitness", "recovery", "maintenance", "other"]
GoalStatus = Literal["active", "paused", "completed", "cancelled"]
ConstraintKind = Literal["allergy", "pain", "contraindication", "risk", "other"]
Severity = Literal["low", "medium", "high", "critical"]
Source = Literal["user", "agent", "import", "system"]


def _clean_text(value: str | None, *, max_length: int, required: bool = False) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("内容必须是字符串")
    cleaned = value.strip()
    if required and not cleaned:
        raise ValueError("内容不能为空")
    if len(cleaned) > max_length:
        raise ValueError(f"内容不能超过 {max_length} 个字符")
    return cleaned


def _clean_list(values: list[str] | None, *, max_items: int = 50) -> list[str] | None:
    if values is None:
        return None
    if not isinstance(values, list):
        raise ValueError("内容必须是字符串列表")
    if len(values) > max_items:
        raise ValueError(f"列表最多包含 {max_items} 项")
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            raise ValueError("列表项必须是字符串")
        item = _clean_text(value, max_length=128, required=True)
        assert item is not None
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _strict_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("该字段必须是整数")
    return value


def _strict_number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("该字段必须是数字")
    try:
        number = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("该字段必须是有限数字") from exc
    if not math.isfinite(number):
        raise ValueError("该字段必须是有限数字")
    return number


def _finite_nonnegative(value: Any) -> float | None:
    if value is None:
        return None
    value = _strict_number(value)
    assert value is not None
    if not math.isfinite(value) or value < 0:
        raise ValueError("target_value 必须是非负有限数字")
    return value


class FitnessProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    age: int | None = Field(default=None, ge=1, le=120)
    gender: str | None = Field(default=None, max_length=32)
    height_cm: float | None = Field(default=None, ge=30, le=250)
    weight_kg: float | None = Field(default=None, ge=1, le=500)
    body_fat_pct: float | None = Field(default=None, ge=0, le=100)
    primary_goal: str | None = Field(default=None, max_length=64)
    training_experience: str | None = Field(default=None, max_length=64)
    training_frequency_per_week: int | None = Field(default=None, ge=0, le=7)
    equipment: list[str] | None = None
    available_minutes: int | None = Field(default=None, ge=1, le=600)
    preferred_exercises: list[str] | None = None
    dietary_preferences: list[str] | None = None
    timezone: str | None = Field(default=None, max_length=64)
    health_constraints: list["HealthConstraintInput"] | None = Field(default=None, max_length=50)
    source: Source | None = None

    _clean_gender = field_validator("gender", "primary_goal", "training_experience", mode="before")(
        lambda value: _clean_text(value, max_length=64)
    )
    _clean_lists = field_validator("equipment", "preferred_exercises", "dietary_preferences", mode="before")(
        _clean_list
    )
    _strict_ints = field_validator("age", "training_frequency_per_week", "available_minutes", mode="before")(
        _strict_int
    )
    _strict_numbers = field_validator("height_cm", "weight_kg", "body_fat_pct", mode="before")(
        _strict_number
    )

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("timezone 不是有效的 IANA 时区") from exc
        return value

    @field_validator("timezone", "source", mode="before")
    @classmethod
    def require_non_null_profile_fields(cls, value):
        if value is None:
            raise ValueError("该字段不能为 null")
        return value


class HealthConstraintInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ConstraintKind
    value: str = Field(min_length=1, max_length=500)
    severity: Severity = "medium"
    active: bool = True
    source: Source = "user"

    @field_validator("value")
    @classmethod
    def clean_value(cls, value: str) -> str:
        return _clean_text(value, max_length=500, required=True) or ""

    @field_validator("active", mode="before")
    @classmethod
    def strict_active(cls, value):
        if not isinstance(value, bool):
            raise ValueError("active 必须是布尔值")
        return value


class FitnessGoalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    goal_type: GoalType
    target_value: float | None = None
    unit: str | None = Field(default=None, max_length=32)
    start_date: date | None = None
    end_date: date | None = None
    status: GoalStatus = "active"
    notes: str = Field(default="", max_length=2000)
    source: Source = "user"

    _validate_target = field_validator("target_value", mode="before")(_finite_nonnegative)

    @field_validator("unit", "notes", mode="before")
    @classmethod
    def clean_optional_text(cls, value, info):
        if value is None:
            return None if value is None else ""
        return _clean_text(value, max_length=2000) or ""

    @model_validator(mode="after")
    def dates_are_ordered(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date 不能早于 start_date")
        return self


class FitnessGoalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    goal_type: GoalType | None = None
    target_value: float | None = None
    unit: str | None = Field(default=None, max_length=32)
    start_date: date | None = None
    end_date: date | None = None
    status: GoalStatus | None = None
    notes: str | None = Field(default=None, max_length=2000)
    source: Source | None = None

    _validate_target = field_validator("target_value", mode="before")(_finite_nonnegative)

    @field_validator("unit", "notes", mode="before")
    @classmethod
    def clean_optional_text(cls, value, info):
        if value is None:
            return "" if info.field_name == "notes" else None
        return _clean_text(value, max_length=2000)

    @field_validator("goal_type", "status", "source", mode="before")
    @classmethod
    def require_non_null_goal_fields(cls, value):
        if value is None:
            raise ValueError("该字段不能为 null")
        return value


class HealthConstraintCreate(HealthConstraintInput):
    user_id: str = ""


class HealthConstraintPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    kind: ConstraintKind | None = None
    value: str | None = Field(default=None, min_length=1, max_length=500)
    severity: Severity | None = None
    active: bool | None = None
    source: Source | None = None

    @field_validator("value")
    @classmethod
    def clean_value(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("value 不能为 null")
        return _clean_text(value, max_length=500, required=True) or ""

    @field_validator("kind", "active", "source", mode="before")
    @classmethod
    def require_non_null_constraint_fields(cls, value):
        if value is None:
            raise ValueError("该字段不能为 null")
        return value

    @field_validator("active", mode="before")
    @classmethod
    def strict_active(cls, value):
        if value is not None and not isinstance(value, bool):
            raise ValueError("active 必须是布尔值")
        return value


class BodyMetricCreate(BaseModel):
    """Validated input for an append-only body measurement history row."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    measurement_date: date = Field(default_factory=date.today)
    weight_kg: float | None = Field(default=None, ge=1, le=500)
    body_fat_pct: float | None = Field(default=None, ge=0, le=100)
    waist_cm: float | None = Field(default=None, ge=1, le=300)
    hip_cm: float | None = Field(default=None, ge=1, le=300)
    chest_cm: float | None = Field(default=None, ge=1, le=300)
    arm_cm: float | None = Field(default=None, ge=1, le=150)
    thigh_cm: float | None = Field(default=None, ge=1, le=200)
    calf_cm: float | None = Field(default=None, ge=1, le=150)
    circumferences: dict[str, float] = Field(default_factory=dict, max_length=20)
    notes: str = Field(default="", max_length=1000)
    source: Source = "user"
    idempotency_key: str = Field(min_length=1, max_length=128)

    _strict_numbers = field_validator(
        "weight_kg", "body_fat_pct", "waist_cm", "hip_cm", "chest_cm",
        "arm_cm", "thigh_cm", "calf_cm", mode="before"
    )(_strict_number)

    @field_validator("circumferences", mode="before")
    @classmethod
    def validate_circumferences(cls, value):
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("circumferences 必须是对象")
        if len(value) > 20:
            raise ValueError("circumferences 最多包含 20 项")
        result: dict[str, float] = {}
        for key, item in value.items():
            name = _clean_text(str(key), max_length=64, required=True)
            number = _strict_number(item)
            if number is None or number <= 0 or number > 300:
                raise ValueError("围度必须是 0 到 300 之间的有限正数")
            result[name] = number
        return result

    @field_validator("notes", "idempotency_key", mode="before")
    @classmethod
    def clean_body_metric_text(cls, value, info):
        return _clean_text(value, max_length=1000 if info.field_name == "notes" else 128, required=True) or ""

    @model_validator(mode="after")
    def require_measurement(self):
        standard = (
            self.weight_kg, self.body_fat_pct, self.waist_cm, self.hip_cm,
            self.chest_cm, self.arm_cm, self.thigh_cm, self.calf_cm,
        )
        if not any(item is not None for item in standard) and not self.circumferences:
            raise ValueError("至少需要记录一项体重、体脂或围度")
        return self


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    confirm: StrictBool = False


# Keep P0-2 contracts discoverable from the original fitness schema module.
from .workout_schemas import (  # noqa: E402,F401
    ExerciseListResponse,
    ExerciseResponse,
    WorkoutDayInput,
    WorkoutPlanCreate,
    WorkoutPlanConfirmRequest,
    WorkoutPlanGenerateRequest,
    WorkoutPlanPatch,
    WorkoutPlanResponse,
    WorkoutPrescriptionInput,
    WorkoutSessionFinish,
    WorkoutSessionResponse,
    WorkoutSessionStart,
    WorkoutSetLogCreate,
)
from .nutrition_schemas import (  # noqa: E402,F401
    NutritionTargetCalculate,
    NutritionTargetCreate,
    NutritionTargetPatch,
    MealPlanCreate,
    MealPlanGenerateRequest,
    MealReplaceRequest,
    MealLogCreate,
)

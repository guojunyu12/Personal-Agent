"""Pydantic contracts for the P0-2 workout domain."""

from __future__ import annotations

from datetime import date, datetime
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator


PlanStatus = Literal["draft", "active", "paused", "completed", "archived"]
GoalType = Literal["fat_loss", "muscle_gain", "strength", "fitness", "recovery", "maintenance", "other"]
Difficulty = Literal["beginner", "intermediate", "advanced"]
SessionStatus = Literal["in_progress", "completed", "cancelled"]


def _text(value: Any, *, max_length: int, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError("内容必须是字符串")
    value = value.strip()
    if required and not value:
        raise ValueError("内容不能为空")
    if len(value) > max_length:
        raise ValueError(f"内容不能超过 {max_length} 个字符")
    return value


def _strict_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("该字段必须是整数")
    return value


def _strict_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("该字段必须是数字")
    try:
        value = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError("该字段必须是有限数字") from exc
    if not math.isfinite(value):
        raise ValueError("该字段必须是有限数字")
    return value


def _string_list(values: Any, *, max_items: int = 20, max_length: int = 256) -> list[str]:
    if not isinstance(values, list):
        raise ValueError("必须是字符串列表")
    if len(values) > max_items:
        raise ValueError(f"列表最多包含 {max_items} 项")
    result: list[str] = []
    for item in values:
        result.append(_text(item, max_length=max_length, required=True))
    return result


class ExerciseResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    slug: str
    name: str
    category: str
    target_muscles: list[str]
    equipment: list[str]
    difficulty: Difficulty
    cautions: list[str]
    steps: list[str]
    source: str


class ExerciseListResponse(BaseModel):
    exercises: list[ExerciseResponse]


class WorkoutPrescriptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exercise_id: int = Field(ge=1)
    order_index: int = Field(default=1, ge=1, le=100)
    sets: int = Field(ge=1, le=100)
    reps: int | None = Field(default=None, ge=1, le=1000)
    duration_seconds: int | None = Field(default=None, ge=1, le=86400)
    weight_kg: float | None = Field(default=None, ge=0, le=1000)
    rest_seconds: int = Field(default=60, ge=0, le=3600)
    intensity: str | None = Field(default=None, max_length=64)
    notes: str = Field(default="", max_length=1000)
    alternatives: list[int] = Field(default_factory=list, max_length=10)

    _strict_ints = field_validator("exercise_id", "order_index", "sets", "reps", "duration_seconds", "rest_seconds", mode="before")(
        _strict_int
    )
    _strict_weight = field_validator("weight_kg", mode="before")(_strict_float)

    @field_validator("intensity", "notes", mode="before")
    @classmethod
    def clean_text(cls, value: Any, info):
        if value is None and info.field_name == "intensity":
            return None
        if value is None:
            raise ValueError("notes 不能为 null")
        return _text(value, max_length=1000)

    @field_validator("alternatives", mode="before")
    @classmethod
    def strict_alternatives(cls, value):
        if value is None:
            raise ValueError("alternatives 不能为 null")
        if not isinstance(value, list) or any(isinstance(item, bool) or not isinstance(item, int) for item in value):
            raise ValueError("alternatives 必须是整数列表")
        return value

    @model_validator(mode="after")
    def reps_or_duration(self):
        if self.reps is None and self.duration_seconds is None:
            raise ValueError("动作处方必须提供 reps 或 duration_seconds")
        return self


class WorkoutDayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    week_number: int = Field(ge=1, le=52)
    day_number: int = Field(ge=1, le=7)
    title: str = Field(min_length=1, max_length=160)
    focus: str = Field(default="", max_length=160)
    notes: str = Field(default="", max_length=1000)
    prescriptions: list[WorkoutPrescriptionInput] = Field(default_factory=list, max_length=50)

    _strict_ints = field_validator("week_number", "day_number", mode="before")(_strict_int)

    @field_validator("title", "focus", "notes", mode="before")
    @classmethod
    def clean_text(cls, value, info):
        if value is None and info.field_name in {"focus", "notes"}:
            return ""
        return _text(value, max_length=160 if info.field_name != "notes" else 1000, required=info.field_name == "title")


class WorkoutPlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    title: str = Field(min_length=1, max_length=160)
    goal_type: GoalType
    cycle_weeks: int = Field(ge=1, le=52)
    start_date: date | None = None
    end_date: date | None = None
    status: PlanStatus = "draft"
    source: Literal["user", "agent", "import", "system"] = "user"
    idempotency_key: str = Field(min_length=1, max_length=128)
    training_days: list[WorkoutDayInput] = Field(default_factory=list, max_length=52)

    _strict_cycle = field_validator("cycle_weeks", mode="before")(_strict_int)

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value):
        return _text(value, max_length=160, required=True)

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def clean_key(cls, value):
        return _text(value, max_length=128, required=True)

    @model_validator(mode="after")
    def dates_are_ordered(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date 不能早于 start_date")
        if self.end_date and self.start_date is None:
            raise ValueError("提供 end_date 时必须提供 start_date")
        return self


class WorkoutPlanPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    title: str | None = Field(default=None, max_length=160)
    goal_type: GoalType | None = None
    cycle_weeks: int | None = Field(default=None, ge=1, le=52)
    start_date: date | None = None
    end_date: date | None = None
    status: PlanStatus | None = None
    source: Literal["user", "agent", "import", "system"] | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    training_days: list[WorkoutDayInput] | None = Field(default=None, max_length=52)

    _strict_cycle = field_validator("cycle_weeks", mode="before")(_strict_int)

    @field_validator("title", mode="before")
    @classmethod
    def clean_title(cls, value):
        if value is None:
            raise ValueError("title 不能为 null")
        return _text(value, max_length=160, required=True)

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def clean_optional_key(cls, value):
        if value is None:
            return None
        return _text(value, max_length=128, required=True)

    @field_validator("goal_type", "cycle_weeks", "status", "source", mode="before")
    @classmethod
    def require_non_null_plan_fields(cls, value):
        if value is None:
            raise ValueError("该字段不能为 null")
        return value

    @model_validator(mode="after")
    def dates_are_ordered(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date 不能早于 start_date")
        return self


class WorkoutPlanResponse(BaseModel):
    id: int
    title: str
    goal_type: str
    cycle_weeks: int
    start_date: str | None
    end_date: str | None
    status: str
    version: int
    source: str
    created_at: str | None
    updated_at: str | None
    training_days: list[dict[str, Any]]


class WorkoutPlanGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    title: str | None = Field(default=None, max_length=160)
    goal_type: GoalType | None = None
    cycle_weeks: int = Field(default=1, ge=1, le=52)
    start_date: date | None = None
    end_date: date | None = None
    idempotency_key: str = Field(min_length=1, max_length=128)

    _strict_cycle = field_validator("cycle_weeks", mode="before")(_strict_int)

    @field_validator("title", mode="before")
    @classmethod
    def clean_optional_title(cls, value):
        if value is None:
            return None
        return _text(value, max_length=160, required=True)

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def clean_key(cls, value):
        return _text(value, max_length=128, required=True)

    @model_validator(mode="after")
    def dates_are_ordered(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date 不能早于 start_date")
        if self.end_date and self.start_date is None:
            raise ValueError("提供 end_date 时必须提供 start_date")
        return self


class WorkoutPlanConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    draft_key: str = Field(min_length=1, max_length=128)
    confirm: StrictBool = False
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("draft_key", "idempotency_key", mode="before")
    @classmethod
    def clean_keys(cls, value, info):
        if value is None and info.field_name == "idempotency_key":
            return None
        return _text(value, max_length=128, required=True)


class WorkoutSessionStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    plan_id: int | None = Field(default=None, ge=1)
    training_day_id: int | None = Field(default=None, ge=1)
    started_at: datetime | None = None
    notes: str = Field(default="", max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=128)

    _strict_ids = field_validator("plan_id", "training_day_id", mode="before")(_strict_int)

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, value):
        return _text(value, max_length=2000) if value is not None else ""

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def clean_key(cls, value):
        return _text(value, max_length=128, required=True)


class WorkoutSetLogCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    prescription_id: int | None = Field(default=None, ge=1)
    exercise_id: int = Field(ge=1)
    set_number: int = Field(ge=1, le=100)
    completed: StrictBool = True
    reps: int | None = Field(default=None, ge=1, le=1000)
    duration_seconds: int | None = Field(default=None, ge=1, le=86400)
    weight_kg: float | None = Field(default=None, ge=0, le=1000)
    rpe: float | None = Field(default=None, ge=0, le=10)
    notes: str = Field(default="", max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=128)

    _strict_ints = field_validator("prescription_id", "exercise_id", "set_number", "reps", "duration_seconds", mode="before")(
        _strict_int
    )
    _strict_numbers = field_validator("weight_kg", "rpe", mode="before")(_strict_float)

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, value):
        return _text(value, max_length=2000) if value is not None else ""

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def clean_key(cls, value):
        return _text(value, max_length=128, required=True)

    @model_validator(mode="after")
    def has_measurement(self):
        if self.reps is None and self.duration_seconds is None:
            raise ValueError("动作打卡必须提供 reps 或 duration_seconds")
        return self


class WorkoutSessionFinish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = ""
    duration_seconds: int | None = Field(default=None, ge=1, le=86400)
    fatigue_rpe: float | None = Field(default=None, ge=0, le=10)
    ended_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=2000)

    _strict_duration = field_validator("duration_seconds", mode="before")(_strict_int)
    _strict_rpe = field_validator("fatigue_rpe", mode="before")(_strict_float)

    @field_validator("notes", mode="before")
    @classmethod
    def clean_notes(cls, value):
        if value is None:
            return None
        return _text(value, max_length=2000)


class WorkoutSessionResponse(BaseModel):
    id: int
    plan_id: int | None
    training_day_id: int | None
    status: SessionStatus
    started_at: str | None
    ended_at: str | None
    duration_seconds: int | None
    fatigue_rpe: float | None
    completion_rate: float | None
    notes: str
    sets: list[dict[str, Any]]
    created_at: str | None
    updated_at: str | None

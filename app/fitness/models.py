"""Private ORM models for the P0-1 fitness profile domain."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


class FitnessProfile(Base):
    __tablename__ = "fitness_profiles"
    __table_args__ = (UniqueConstraint("user_id", name="uq_fitness_profile_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    age: Mapped[int | None] = mapped_column(Integer)
    gender: Mapped[str | None] = mapped_column(String(32))
    height_cm: Mapped[float | None] = mapped_column(Float)
    weight_kg: Mapped[float | None] = mapped_column(Float)
    body_fat_pct: Mapped[float | None] = mapped_column(Float)
    primary_goal: Mapped[str | None] = mapped_column(String(64))
    training_experience: Mapped[str | None] = mapped_column(String(64))
    training_frequency_per_week: Mapped[int | None] = mapped_column(Integer)
    available_minutes: Mapped[int | None] = mapped_column(Integer)
    equipment_json: Mapped[str] = mapped_column(Text, default="[]")
    preferred_exercises_json: Mapped[str] = mapped_column(Text, default="[]")
    dietary_preferences_json: Mapped[str] = mapped_column(Text, default="[]")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")
    source: Mapped[str] = mapped_column(String(32), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FitnessGoal(Base):
    __tablename__ = "fitness_goals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    goal_type: Mapped[str] = mapped_column(String(64))
    target_value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(32))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(32), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class HealthConstraint(Base):
    __tablename__ = "health_constraints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    value: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(16), default="medium")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    source: Mapped[str] = mapped_column(String(32), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class BodyMetricRecord(Base):
    """User-owned historical body measurements."""

    __tablename__ = "fitness_body_metrics"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_fitness_body_metric_idempotency"),
        Index("ix_fitness_body_metrics_user_date", "user_id", "measurement_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    measurement_date: Mapped[date] = mapped_column(Date, default=date.today, index=True)
    weight_kg: Mapped[float | None] = mapped_column(Float)
    body_fat_pct: Mapped[float | None] = mapped_column(Float)
    waist_cm: Mapped[float | None] = mapped_column(Float)
    hip_cm: Mapped[float | None] = mapped_column(Float)
    chest_cm: Mapped[float | None] = mapped_column(Float)
    arm_cm: Mapped[float | None] = mapped_column(Float)
    thigh_cm: Mapped[float | None] = mapped_column(Float)
    calf_cm: Mapped[float | None] = mapped_column(Float)
    circumferences_json: Mapped[str] = mapped_column(Text, default="{}")
    notes: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(32), default="user")
    idempotency_key: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class HealthDataRecord(Base):
    """Normalized user health data imported from manual or device providers.

    A row represents one scalar observation.  The provider/device/time/type
    tuple is the stable de-duplication key; ``payload_json`` keeps only the
    normalized, non-credential metadata needed for source traceability.
    """

    __tablename__ = "fitness_health_data"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "provider", "device_id", "data_type", "observed_at",
            name="uq_fitness_health_data_observation",
        ),
        UniqueConstraint("user_id", "idempotency_key", name="uq_fitness_health_data_idempotency"),
        Index("ix_fitness_health_data_user_time", "user_id", "observed_at"),
        Index("ix_fitness_health_data_user_type_time", "user_id", "data_type", "observed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    provider: Mapped[str] = mapped_column(String(64), default="manual", index=True)
    device_id: Mapped[str] = mapped_column(String(128), default="manual", index=True)
    data_type: Mapped[str] = mapped_column(String(64), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32))
    source_ref: Mapped[str] = mapped_column(String(256), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    anomaly_flags_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class HealthDataImportFailure(Base):
    """Redacted per-row import failure metadata; raw payload is never stored."""

    __tablename__ = "fitness_health_data_import_failures"
    __table_args__ = (
        Index("ix_fitness_health_import_failures_user_time", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    provider: Mapped[str] = mapped_column(String(64), default="manual")
    source_ref: Mapped[str] = mapped_column(String(256), default="")
    idempotency_key: Mapped[str] = mapped_column(String(160), default="")
    row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str] = mapped_column(String(64), default="invalid_record")
    error_message: Mapped[str] = mapped_column(String(256), default="导入记录无效")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class HealthProviderConnection(Base):
    """User-scoped provider/device connection state.

    Only non-secret configuration metadata is retained. Credentials and raw
    health payloads stay outside this table; adapters receive them per sync
    request and return normalized records.
    """

    __tablename__ = "fitness_health_provider_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "device_id", name="uq_fitness_health_provider_device"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_fitness_health_provider_idempotency"),
        Index("ix_fitness_health_provider_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    device_id: Mapped[str] = mapped_column(String(128), index=True)
    display_name: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(24), default="manual/mock", index=True)
    authorization_status: Mapped[str] = mapped_column(String(24), default="not_required")
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str] = mapped_column(String(64), default="")
    last_error_message: Mapped[str] = mapped_column(String(256), default="")
    sync_attempts: Mapped[int] = mapped_column(Integer, default=0)
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class HealthDataSyncJob(Base):
    """Redacted sync attempt ledger; raw CSV/JSON content is never persisted."""

    __tablename__ = "fitness_health_data_sync_jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_fitness_health_sync_idempotency"),
        Index("ix_fitness_health_sync_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    connection_id: Mapped[int] = mapped_column(Integer, index=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    device_id: Mapped[str] = mapped_column(String(128), default="")
    format: Mapped[str] = mapped_column(String(16), default="")
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    records_created: Mapped[int] = mapped_column(Integer, default=0)
    records_replayed: Mapped[int] = mapped_column(Integer, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str] = mapped_column(String(64), default="")
    error_message: Mapped[str] = mapped_column(String(256), default="")
    idempotency_key: Mapped[str] = mapped_column(String(160), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# Re-export the P0-2 models from the established fitness model module so
# integrations importing ``app.fitness.models`` remain discoverable.
from .workout_models import (  # noqa: E402,F401
    ExerciseLibrary,
    WorkoutDay,
    WorkoutPlan,
    WorkoutPlanDraft,
    WorkoutPrescription,
    WorkoutSession,
    WorkoutSetLog,
)
from .nutrition_models import (  # noqa: E402,F401
    FoodIngredient,
    Ingredient,
    IngredientLibrary,
    Meal,
    NutritionTarget,
    MealPlan,
    MealPlanMeal,
    MealItem,
    MealLog,
)

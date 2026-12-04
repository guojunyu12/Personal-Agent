"""P0-3 nutrition domain persistence models."""
from __future__ import annotations
from datetime import date, datetime, timezone
from sqlalchemy import Boolean, Date, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db import Base

def now() -> datetime:
    return datetime.now(timezone.utc)

class IngredientLibrary(Base):
    __tablename__ = "ingredients"
    __table_args__ = (UniqueConstraint("slug", name="uq_ingredients_slug"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(96), index=True)
    name_zh: Mapped[str] = mapped_column(String(128), index=True)
    category: Mapped[str] = mapped_column(String(64), index=True)
    calories_per_100g: Mapped[float] = mapped_column(Float)
    protein_per_100g: Mapped[float] = mapped_column(Float)
    carbs_per_100g: Mapped[float] = mapped_column(Float)
    fat_per_100g: Mapped[float] = mapped_column(Float)
    fiber_per_100g: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(24), default="g")
    allergens_json: Mapped[str] = mapped_column(Text, default="[]")
    substitutes_json: Mapped[str] = mapped_column(Text, default="[]")
    source: Mapped[str] = mapped_column(String(32), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class NutritionTarget(Base):
    __tablename__ = "nutrition_targets"
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key", name="uq_nutrition_target_idempotency"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    calories: Mapped[float] = mapped_column(Float)
    protein_g: Mapped[float] = mapped_column(Float)
    carbs_g: Mapped[float] = mapped_column(Float)
    fat_g: Mapped[float] = mapped_column(Float)
    meals_per_day: Mapped[int] = mapped_column(Integer)
    allergies_json: Mapped[str] = mapped_column(Text, default="[]")
    avoid_foods_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class MealPlan(Base):
    __tablename__ = "meal_plans"
    __table_args__ = (UniqueConstraint("user_id", "plan_date", "idempotency_key", name="uq_meal_plan_idempotency"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    plan_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(32), default="agent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class MealPlanMeal(Base):
    __tablename__ = "meal_plan_meals"
    __table_args__ = (UniqueConstraint("meal_plan_id", "meal_type", name="uq_meal_plan_meal_type"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    meal_plan_id: Mapped[int] = mapped_column(Integer, index=True)
    meal_type: Mapped[str] = mapped_column(String(24), index=True)
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    calories: Mapped[float] = mapped_column(Float, default=0)
    protein_g: Mapped[float] = mapped_column(Float, default=0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0)
    fat_g: Mapped[float] = mapped_column(Float, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="active")
    source: Mapped[str] = mapped_column(String(32), default="agent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class MealItem(Base):
    __tablename__ = "meal_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    meal_id: Mapped[int] = mapped_column(Integer, index=True)
    ingredient_id: Mapped[int] = mapped_column(Integer, index=True)
    grams: Mapped[float] = mapped_column(Float)
    calories: Mapped[float] = mapped_column(Float, default=0)
    protein_g: Mapped[float] = mapped_column(Float, default=0)
    carbs_g: Mapped[float] = mapped_column(Float, default=0)
    fat_g: Mapped[float] = mapped_column(Float, default=0)
    replaced_from_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    replacement_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="active")
    source: Mapped[str] = mapped_column(String(32), default="agent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class MealLog(Base):
    __tablename__ = "meal_logs"
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key", name="uq_meal_log_idempotency"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    log_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    meal_type: Mapped[str] = mapped_column(String(24), index=True)
    meal_plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    meal_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    actual_calories: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_protein_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_carbs_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_fat_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    portion_grams: Mapped[float | None] = mapped_column(Float, nullable=True)
    image_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    completed: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(32), default="recorded")
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FoodImageReference(Base):
    """Privacy-safe reference to an image held by an external uploader.

    Original bytes, data URLs and filenames are never persisted here.
    """

    __tablename__ = "food_image_references"
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key", name="uq_food_image_idempotency"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    image_ref: Mapped[str] = mapped_column(String(512))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    content_type: Mapped[str] = mapped_column(String(96), default="image/jpeg")
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="referenced", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FoodRecognitionDraft(Base):
    """Structured, user-confirmable food recognition result."""

    __tablename__ = "food_recognition_drafts"
    __table_args__ = (UniqueConstraint("user_id", "image_id", "idempotency_key", name="uq_food_recognition_idempotency"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), index=True)
    image_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    candidates_json: Mapped[str] = mapped_column(Text, default="[]")
    nutrition_summary_json: Mapped[str] = mapped_column(Text, default="{}")
    needs_confirmation_json: Mapped[str] = mapped_column(Text, default="[]")
    notes: Mapped[str] = mapped_column(Text, default="")
    vision_mode: Mapped[str] = mapped_column(String(32), default="mock")
    idempotency_key: Mapped[str] = mapped_column(String(128))
    meal_log_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# Descriptive aliases keep the domain model easy to discover without creating
# duplicate tables or competing persistence paths.
FoodIngredient = IngredientLibrary
Ingredient = IngredientLibrary
Meal = MealPlanMeal

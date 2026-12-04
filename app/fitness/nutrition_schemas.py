"""P0-3 nutrition API contracts."""
from __future__ import annotations
from datetime import date
import math
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

MealType = Literal["breakfast", "lunch", "dinner", "snack"]
TargetSource = Literal["user", "agent", "import", "system"]

def _list(v: Any) -> list[str]:
    if v is None: raise ValueError("列表不能为 null")
    if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v): raise ValueError("必须是非空字符串列表")
    return [x.strip() for x in v]

def _number(v: Any):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("该字段必须是数字")
    value = float(v)
    if not math.isfinite(value):
        raise ValueError("该字段必须是有限数字")
    return value

def _integer(v: Any):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError("该字段必须是整数")
    return v

def _nutrition_aliases(values):
    if not isinstance(values, dict):
        return values
    values = dict(values)
    aliases = {
        "daily_calories": "calories",
        "protein": "protein_g",
        "carbs": "carbs_g",
        "fat": "fat_g",
    }
    for alias, canonical in aliases.items():
        if canonical not in values and alias in values:
            values[canonical] = values[alias]
        values.pop(alias, None)
    return values

class NutritionTargetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    effective_date: date | None = None
    calories: float = Field(gt=0, le=10000)
    protein_g: float = Field(ge=0, le=1000)
    carbs_g: float = Field(ge=0, le=2000)
    fat_g: float = Field(ge=0, le=1000)
    meals_per_day: int = Field(ge=1, le=12)
    allergies: list[str] = Field(default_factory=list, max_length=50)
    avoid_foods: list[str] = Field(default_factory=list, max_length=100)
    source: TargetSource = "user"
    idempotency_key: str = Field(min_length=1, max_length=128)
    @model_validator(mode="before")
    @classmethod
    def accept_nutrition_aliases(cls, values): return _nutrition_aliases(values)
    @field_validator("allergies", "avoid_foods", mode="before")
    @classmethod
    def lists(cls, v): return _list(v) if v else []
    _strict_numbers = field_validator("calories", "protein_g", "carbs_g", "fat_g", mode="before")(_number)
    _strict_meals = field_validator("meals_per_day", mode="before")(_integer)

class NutritionTargetPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    effective_date: date | None = None
    calories: float | None = Field(default=None, gt=0, le=10000)
    protein_g: float | None = Field(default=None, ge=0, le=1000)
    carbs_g: float | None = Field(default=None, ge=0, le=2000)
    fat_g: float | None = Field(default=None, ge=0, le=1000)
    meals_per_day: int | None = Field(default=None, ge=1, le=12)
    allergies: list[str] | None = Field(default=None, max_length=50)
    avoid_foods: list[str] | None = Field(default=None, max_length=100)
    source: TargetSource | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    @model_validator(mode="before")
    @classmethod
    def accept_nutrition_aliases(cls, values): return _nutrition_aliases(values)
    @field_validator("allergies", "avoid_foods", mode="before")
    @classmethod
    def lists(cls, v): return _list(v) if v is not None else None
    _strict_numbers = field_validator("calories", "protein_g", "carbs_g", "fat_g", mode="before")(_number)
    _strict_meals = field_validator("meals_per_day", mode="before")(_integer)

class NutritionTargetCalculate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    effective_date: date | None = None
    calories: float | None = Field(default=None, gt=0, le=10000)
    protein_g: float | None = Field(default=None, ge=0, le=1000)
    carbs_g: float | None = Field(default=None, ge=0, le=2000)
    fat_g: float | None = Field(default=None, ge=0, le=1000)
    meals_per_day: int = Field(default=4, ge=1, le=12)
    allergies: list[str] = Field(default_factory=list, max_length=50)
    avoid_foods: list[str] = Field(default_factory=list, max_length=100)
    source: TargetSource = "agent"
    idempotency_key: str = Field(min_length=1, max_length=128)
    @model_validator(mode="before")
    @classmethod
    def accept_nutrition_aliases(cls, values): return _nutrition_aliases(values)
    @field_validator("allergies", "avoid_foods", mode="before")
    @classmethod
    def lists(cls, v): return _list(v) if v else []
    _strict_numbers = field_validator("calories", "protein_g", "carbs_g", "fat_g", mode="before")(_number)
    _strict_meals = field_validator("meals_per_day", mode="before")(_integer)

class MealItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ingredient_id: int = Field(ge=1)
    grams: float = Field(gt=0, le=10000)
    _strict_ingredient = field_validator("ingredient_id", mode="before")(_integer)
    _strict_grams = field_validator("grams", mode="before")(_number)

class MealInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    meal_type: MealType
    notes: str = Field(default="", max_length=1000)
    items: list[MealItemInput] = Field(default_factory=list, max_length=100)

class MealPlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    plan_date: date
    target_id: int | None = Field(default=None, ge=1)
    notes: str = Field(default="", max_length=1000)
    meals: list[MealInput] = Field(default_factory=list, max_length=12)
    source: TargetSource = "agent"
    idempotency_key: str = Field(min_length=1, max_length=128)
    @model_validator(mode="before")
    @classmethod
    def accept_date_alias(cls, values):
        if isinstance(values, dict) and "plan_date" not in values and "date" in values:
            values = dict(values)
            values["plan_date"] = values["date"]
            values.pop("date", None)
        return values
    _strict_target = field_validator("target_id", mode="before")(_integer)

class MealPlanGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    plan_date: date
    target_id: int | None = Field(default=None, ge=1)
    meal_types: list[MealType] = Field(default_factory=lambda: ["breakfast", "lunch", "dinner", "snack"], max_length=4)
    source: TargetSource = "agent"
    idempotency_key: str = Field(min_length=1, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def accept_date_alias(cls, values):
        if isinstance(values, dict) and "plan_date" not in values and "date" in values:
            values = dict(values)
            values["plan_date"] = values["date"]
            values.pop("date", None)
        return values
    _strict_target = field_validator("target_id", mode="before")(_integer)

class MealReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    meal_item_id: int = Field(ge=1)
    replacement_ingredient_id: int = Field(ge=1)
    grams: float | None = Field(default=None, gt=0, le=10000)
    idempotency_key: str = Field(min_length=1, max_length=128)
    _strict_ids = field_validator("meal_item_id", "replacement_ingredient_id", mode="before")(_integer)
    _strict_grams = field_validator("grams", mode="before")(_number)

class MealLogCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    log_date: date
    meal_type: MealType
    meal_plan_id: int | None = Field(default=None, ge=1)
    meal_id: int | None = Field(default=None, ge=1)
    actual_calories: float | None = Field(default=None, ge=0, le=10000)
    actual_protein_g: float | None = Field(default=None, ge=0, le=1000)
    actual_carbs_g: float | None = Field(default=None, ge=0, le=2000)
    actual_fat_g: float | None = Field(default=None, ge=0, le=1000)
    portion_grams: float | None = Field(default=None, gt=0, le=10000)
    image_ref: str | None = Field(default=None, max_length=512)
    notes: str = Field(default="", max_length=1000)
    completed: StrictBool = True
    source: TargetSource = "user"
    idempotency_key: str = Field(min_length=1, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def accept_date_alias(cls, values):
        if isinstance(values, dict) and "log_date" not in values and "date" in values:
            values = dict(values)
            values["log_date"] = values["date"]
            values.pop("date", None)
        return values
    _strict_numbers = field_validator("actual_calories", "actual_protein_g", "actual_carbs_g", "actual_fat_g", "portion_grams", mode="before")(_number)
    _strict_ids = field_validator("meal_plan_id", "meal_id", mode="before")(_integer)


class FoodImageReferenceCreate(BaseModel):
    """Create a privacy-safe image reference; image bytes are uploaded elsewhere."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    user_id: str = ""
    image_ref: str = Field(min_length=1, max_length=512)
    sha256: str = Field(min_length=64, max_length=64)
    content_type: str = Field(default="image/jpeg", max_length=96)
    size_bytes: int | None = Field(default=None, ge=1, le=20_000_000)
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator("image_ref", mode="before")
    @classmethod
    def safe_ref(cls, value):
        value = str(value or "").strip()
        if not value or "\n" in value or "\r" in value or value.lower().startswith(("data:", "file://")):
            raise ValueError("图片引用必须是安全的外部引用，不能上传原图内容")
        return value

    @field_validator("sha256", mode="before")
    @classmethod
    def digest(cls, value):
        value = str(value or "").strip().lower()
        if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
            raise ValueError("sha256 必须是 64 位十六进制摘要")
        return value

    @field_validator("content_type", mode="before")
    @classmethod
    def image_content_type(cls, value):
        value = str(value or "").strip().lower()
        if value not in {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}:
            raise ValueError("只支持 JPG、PNG、WebP 或 HEIC 图片")
        return value


class FoodVisionCandidate(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(min_length=1, max_length=128)
    estimated_grams: float | None = Field(default=None, gt=0, le=10000)
    confidence: float = Field(default=0.0, ge=0, le=1)


class FoodVisionOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    candidates: list[FoodVisionCandidate] = Field(default_factory=list, max_length=30)
    notes: str = Field(default="", max_length=1000)


class FoodRecognitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    user_id: str = ""
    idempotency_key: str = Field(min_length=1, max_length=128)
    # Transient only: accepted for the single vision request, never persisted
    # in image references, drafts, traces or audit rows.  The limit covers a
    # base64 data URI for the 10 MB browser upload ceiling.
    transient_image_url: str | None = Field(default=None, max_length=14_000_000)

    @field_validator("transient_image_url", mode="before")
    @classmethod
    def safe_transient_image_url(cls, value):
        if value is None:
            return None
        value = str(value).strip()
        if not value or "\n" in value or "\r" in value:
            raise ValueError("临时图片引用无效")
        low = value.lower()
        if not (low.startswith("https://") or low.startswith("data:image/")):
            raise ValueError("临时图片引用必须是 HTTPS 或 data:image 引用")
        return value


class FoodRecognitionConfirmItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ingredient_id: int = Field(ge=1)
    grams: float = Field(gt=0, le=10000)
    _strict_ids = field_validator("ingredient_id", mode="before")(_integer)
    _strict_grams = field_validator("grams", mode="before")(_number)


class FoodRecognitionConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    user_id: str = ""
    log_date: date
    meal_type: MealType
    items: list[FoodRecognitionConfirmItem] = Field(min_length=1, max_length=100)
    portion_grams: float | None = Field(default=None, gt=0, le=10000)
    notes: str = Field(default="", max_length=1000)
    completed: StrictBool = True
    idempotency_key: str = Field(min_length=1, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def accept_date_alias(cls, values):
        if isinstance(values, dict) and "log_date" not in values and "date" in values:
            values = dict(values)
            values["log_date"] = values["date"]
            values.pop("date", None)
        return values

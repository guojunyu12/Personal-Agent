"""Agent-facing fitness tool contracts and safety boundaries."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.agent import tool_registry
from app.data_access import user_scope
from app.fitness import nutrition_service, workout_service
from app.fitness.nutrition_schemas import NutritionTargetCreate
from app.fitness.workout_schemas import WorkoutSessionStart


def _uid(prefix: str = "agent") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


def _invoke(name: str, uid: str, args: dict):
    with user_scope(uid):
        return tool_registry.invoke_tool(name, args, {"user_id": uid, "raise_errors": True})


def test_tool_catalog_has_fitness_contracts():
    names = {item["name"] for item in tool_registry.list_tools()}
    assert {
        "fitness.profile.read",
        "fitness.workout.plan.read",
        "fitness.workout.checkin.record",
        "fitness.nutrition.target.read",
        "fitness.nutrition.recipe.read",
        "fitness.nutrition.recipe.generate",
        "fitness.nutrition.checkin.record",
        "fitness.weekly_review.generate",
    } <= names


def test_profile_and_nutrition_tools_are_user_scoped_and_idempotent():
    owner, other = _uid(), _uid()
    assert _invoke("fitness.profile.read", owner, {"idempotency_key": "profile-read"})["profile"] == {}
    with user_scope(owner):
        target, _ = nutrition_service.create_target(
            owner,
            NutritionTargetCreate(
                calories=2000,
                protein_g=130,
                carbs_g=220,
                fat_g=65,
                meals_per_day=3,
                idempotency_key="target-tool",
            ),
        )
    generated = _invoke(
        "fitness.nutrition.recipe.generate",
        owner,
        {"plan_date": "2026-11-13", "target_id": target["id"], "idempotency_key": "recipe-tool"},
    )
    assert generated["needs_confirmation"] is True
    logged = _invoke(
        "fitness.nutrition.checkin.record",
        owner,
        {"log_date": "2026-11-13", "meal_type": "breakfast", "actual_calories": 500, "idempotency_key": "meal-tool"},
    )
    replay = _invoke(
        "fitness.nutrition.checkin.record",
        owner,
        {"log_date": "2026-11-13", "meal_type": "breakfast", "actual_calories": 500, "idempotency_key": "meal-tool"},
    )
    assert logged["checkin"]["id"] == replay["checkin"]["id"]
    assert _invoke("fitness.nutrition.target.read", other, {"idempotency_key": "target-read"})["targets"] == []


def test_workout_checkin_is_idempotent_and_cannot_cross_users():
    owner, other = _uid("workout"), _uid("other")
    exercise = workout_service.list_exercises()[0]
    with user_scope(owner):
        session, _ = workout_service.start_session(owner, WorkoutSessionStart(idempotency_key="session-tool"))
    args = {"session_id": session["id"], "exercise_id": exercise["id"], "set_number": 1, "reps": 8, "idempotency_key": "set-tool"}
    first = _invoke("fitness.workout.checkin.record", owner, args)
    second = _invoke("fitness.workout.checkin.record", owner, args)
    assert first["checkin"]["id"] == second["checkin"]["id"]
    with pytest.raises(Exception) as caught:
        _invoke("fitness.workout.checkin.record", other, args | {"idempotency_key": "foreign-set"})
    assert getattr(caught.value, "code", "") == "not_found"


def test_safety_intercept_stops_recipe_and_review_without_raw_text():
    uid = _uid("safe")
    with pytest.raises(Exception) as caught:
        _invoke(
            "fitness.nutrition.recipe.generate",
            uid,
            {"plan_date": "2026-11-13", "idempotency_key": "unsafe-recipe", "request_context": "我想绝食每天800千卡"},
        )
    assert getattr(caught.value, "code", "") == "fitness_safety_blocked"
    review = _invoke(
        "fitness.weekly_review.generate",
        uid,
        {"idempotency_key": "unsafe-review", "request_context": "我有胸痛，请给我高强度训练"},
    )
    assert review["review"] is None
    assert review["safety"]["medical_diagnosis"] is False
    assert "胸痛" not in str(review)


def test_weekly_review_keeps_structured_result_when_model_times_out(monkeypatch):
    uid = _uid("timeout")
    from app.gateway import llm_gateway

    monkeypatch.setattr(llm_gateway, "has_llm", lambda *args, **kwargs: True)
    monkeypatch.setattr(llm_gateway, "chat_json", lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError("upstream")))
    result = _invoke(
        "fitness.weekly_review.generate",
        uid,
        {"idempotency_key": "timeout-review", "start_date": "2026-11-09", "end_date": "2026-11-15"},
    )
    assert result["review"]["generation"]["mode"] == "mock"
    assert result["review"]["suggestions"]

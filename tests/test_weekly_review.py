from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from app import db
from app.data_access import user_scope
from app.fitness.models import BodyMetricRecord, FitnessProfile
from app.fitness.nutrition_models import MealLog, NutritionTarget
from app.fitness.review import generate_weekly_review
from app.fitness.workout_models import WorkoutDay, WorkoutPlan, WorkoutSession


def _at(day: date, hour: int = 8) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)


def test_weekly_review_aggregates_scoped_training_nutrition_and_suggestions(uid):
    period_start = date(2026, 11, 9)
    period_end = date(2026, 11, 15)
    with db.SessionLocal.begin() as session:
        session.add(FitnessProfile(user_id=uid, weight_kg=70, body_fat_pct=20))
        session.add(NutritionTarget(
            user_id=uid, version=1, effective_date=period_start, calories=2000,
            protein_g=120, carbs_g=220, fat_g=60, meals_per_day=3,
        ))
        session.add_all([
            MealLog(user_id=uid, log_date=period_start, meal_type="lunch", actual_calories=1000,
                    actual_protein_g=60, actual_carbs_g=110, actual_fat_g=30, completed=True),
            MealLog(user_id=uid, log_date=period_start, meal_type="dinner", actual_calories=1000,
                    actual_protein_g=60, actual_carbs_g=110, actual_fat_g=30, completed=True),
        ])
        plan = WorkoutPlan(
            user_id=uid, title="一周计划", goal_type="fitness", cycle_weeks=1,
            start_date=period_start, status="active", idempotency_key="review-plan",
        )
        session.add(plan)
        session.flush()
        session.add(WorkoutDay(
            user_id=uid, plan_id=plan.id, plan_version=1, week_number=1,
            day_number=1, title="周一训练", status="active",
        ))
        session.add(WorkoutSession(
            user_id=uid, plan_id=plan.id, status="completed", started_at=_at(period_start),
            ended_at=_at(period_start, 9), duration_seconds=3600, fatigue_rpe=8,
            completion_rate=1.0, idempotency_key="review-session",
        ))

    review = generate_weekly_review(uid, period_start, period_end)
    assert review["training"]["planned_days"] == 1
    assert review["training"]["completed_sessions"] == 1
    assert review["training"]["completion_rate"] == 1.0
    assert review["nutrition"]["achievement_rate"] == 1.0
    assert review["body_metrics"]["current"]["weight_kg"] == 70
    assert any(item["type"] == "high_subjective_fatigue" for item in review["anomalies"])
    assert review["suggestions"]
    assert "医疗诊断" in review["disclaimer"]


def test_weekly_review_is_user_scoped(uid):
    period_start = date(2026, 11, 9)
    period_end = date(2026, 11, 15)
    with user_scope("another-user"), db.SessionLocal.begin() as session:
        session.add(MealLog(
            user_id="another-user", log_date=period_start, meal_type="lunch",
            actual_calories=2000, actual_protein_g=120, actual_carbs_g=220, actual_fat_g=60,
            completed=True,
        ))
    review = generate_weekly_review(uid, period_start, period_end)
    assert review["nutrition"]["logged_days"] == 0
    assert review["nutrition"]["achievement_rate"] is None
    assert review["training"]["sessions"] == 0


def test_weekly_review_rejects_invalid_or_long_period(uid):
    with pytest.raises(ValueError):
        generate_weekly_review(uid, "2026-11-10", "2026-11-09")
    with pytest.raises(ValueError):
        generate_weekly_review(uid, "2026-11-01", "2026-11-08")


def test_weekly_review_includes_scoped_body_metric_trends(uid):
    period_start = date(2026, 11, 9)
    period_end = date(2026, 11, 15)
    with db.SessionLocal.begin() as session:
        session.add_all([
            BodyMetricRecord(
                user_id=uid,
                measurement_date=date(2026, 11, 2),
                weight_kg=72.0,
                body_fat_pct=21.0,
                waist_cm=84.0,
                idempotency_key="body-before",
            ),
            BodyMetricRecord(
                user_id=uid,
                measurement_date=date(2026, 11, 12),
                weight_kg=71.2,
                body_fat_pct=20.5,
                waist_cm=82.5,
                hip_cm=96.0,
                circumferences_json='{"neck_cm": 38}',
                idempotency_key="body-current",
            ),
        ])
    review = generate_weekly_review(uid, period_start, period_end)
    body = review["body_metrics"]
    assert body["history_available"] is True
    assert body["baseline"]["measurement_date"] == "2026-11-02"
    assert body["current"]["measurement_date"] == "2026-11-12"
    assert body["current"]["neck_cm"] == 38.0
    assert body["change"]["weight_kg"] == -0.8
    assert body["change"]["body_fat_pct"] == -0.5
    assert body["change"]["waist_cm"] == -1.5
    assert body["trend"]["weight_kg"] == "down"
    assert body["series"] == [
        {
            "date": "2026-11-12",
            "values": {
                "weight_kg": 71.2,
                "body_fat_pct": 20.5,
                "waist_cm": 82.5,
                "hip_cm": 96.0,
                "chest_cm": None,
                "arm_cm": None,
                "thigh_cm": None,
                "calf_cm": None,
                "neck_cm": 38.0,
            },
        }
    ]


def test_weekly_review_body_metrics_do_not_cross_users(uid):
    period_start = date(2026, 11, 9)
    period_end = date(2026, 11, 15)
    with user_scope("different-user"), db.SessionLocal.begin() as session:
        session.add(BodyMetricRecord(
            user_id="different-user",
            measurement_date=date(2026, 11, 12),
            weight_kg=55.0,
            waist_cm=60.0,
            idempotency_key="other-body",
        ))
    review = generate_weekly_review(uid, period_start, period_end)
    assert review["body_metrics"]["history_available"] is False
    assert review["body_metrics"]["current"]["measurement_date"] is None

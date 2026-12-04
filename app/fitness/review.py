"""User-scoped weekly fitness review aggregation.

The review is deliberately deterministic and local: it summarizes persisted
check-ins and profile data without making a medical assessment or requiring an
LLM. An Agent tool can pass the returned structure to the configured gateway
for wording, while retaining this structured result for tests and auditing.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from typing import Any

from sqlalchemy import select

from app import db
from app.data_access.session import SessionLocal

from .models import BodyMetricRecord, FitnessProfile, HealthDataRecord
from .nutrition_models import MealLog, NutritionTarget
from .workout_models import WorkoutDay, WorkoutPlan, WorkoutSession


def _uid(value: str) -> str:
    uid = str(value or "").strip()
    if not uid:
        raise ValueError("user_id required")
    return uid


def _date(value: date | str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError("日期必须使用 YYYY-MM-DD") from exc


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _audit(uid: str, start: date, end: date) -> None:
    """Write metadata-only audit information; health values stay out of traces."""
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id="fitness-review:weekly",
            user_id=uid,
            intent="fitness_review",
            tool="fitness.weekly_review",
            params={"start_date": start.isoformat(), "end_date": end.isoformat()},
            result_summary="weekly fitness review generated",
        )
    except Exception:
        return


def _planned_days(session, uid: str, start: date, end: date) -> int:
    rows = session.execute(
        select(WorkoutDay, WorkoutPlan)
        .join(WorkoutPlan, WorkoutPlan.id == WorkoutDay.plan_id)
        .where(WorkoutDay.user_id == uid, WorkoutPlan.user_id == uid)
    ).all()
    count = 0
    for day, plan in rows:
        if plan.status in {"archived", "revoked", "cancelled"} or not plan.start_date:
            continue
        scheduled = plan.start_date + timedelta(days=(day.week_number - 1) * 7 + day.day_number - 1)
        if start <= scheduled <= end and day.status not in {"cancelled", "skipped"}:
            count += 1
    return count


def _training_summary(session, uid: str, start: date, end: date) -> dict[str, Any]:
    rows = session.scalars(
        select(WorkoutSession)
        .where(WorkoutSession.user_id == uid)
        .order_by(WorkoutSession.started_at.asc(), WorkoutSession.id.asc())
    ).all()
    sessions = []
    for row in rows:
        if not row.started_at:
            continue
        started_date = row.started_at.date()
        if start <= started_date <= end:
            sessions.append(row)
    completed = [row for row in sessions if row.status == "completed"]
    planned = _planned_days(session, uid, start, end)
    denominator = max(planned, len(sessions))
    completion_rate = round(len(completed) / denominator, 4) if denominator else None
    fatigue_values = [float(row.fatigue_rpe) for row in completed if row.fatigue_rpe is not None]
    avg_fatigue = round(sum(fatigue_values) / len(fatigue_values), 2) if fatigue_values else None
    anomalies: list[dict[str, Any]] = []
    for row in sessions:
        if row.status != "completed":
            anomalies.append({"type": "unfinished_session", "session_id": row.id})
        if row.fatigue_rpe is not None and row.fatigue_rpe >= 8:
            anomalies.append({"type": "high_subjective_fatigue", "session_id": row.id, "rpe": row.fatigue_rpe})
        if row.completion_rate is not None and row.completion_rate < 0.5:
            anomalies.append({"type": "low_session_completion", "session_id": row.id})
    return {
        "planned_days": planned,
        "sessions": len(sessions),
        "completed_sessions": len(completed),
        "completion_rate": completion_rate,
        "average_fatigue_rpe": avg_fatigue,
        "total_duration_seconds": sum(int(row.duration_seconds or 0) for row in completed),
        "anomalies": anomalies,
    }


def _target_for_period(session, uid: str, end: date) -> NutritionTarget | None:
    rows = session.scalars(
        select(NutritionTarget)
        .where(NutritionTarget.user_id == uid)
        .order_by(NutritionTarget.version.desc(), NutritionTarget.id.desc())
    ).all()
    for row in rows:
        if row.effective_date is None or row.effective_date <= end:
            return row
    return None


def _nutrition_summary(session, uid: str, start: date, end: date) -> dict[str, Any]:
    target = _target_for_period(session, uid, end)
    logs = session.scalars(
        select(MealLog)
        .where(MealLog.user_id == uid, MealLog.log_date >= start, MealLog.log_date <= end)
        .order_by(MealLog.log_date.asc(), MealLog.id.asc())
    ).all()
    by_date: dict[date, list[MealLog]] = {}
    for row in logs:
        if row.log_date:
            by_date.setdefault(row.log_date, []).append(row)
    daily: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    target_fields = ("actual_calories", "actual_protein_g", "actual_carbs_g", "actual_fat_g")
    target_values = ("calories", "protein_g", "carbs_g", "fat_g")
    for day, day_logs in by_date.items():
        totals = {field: round(sum(float(getattr(row, field) or 0) for row in day_logs), 2) for field in target_fields}
        ratios: list[float] = []
        if target:
            for actual_field, target_field in zip(target_fields, target_values):
                expected = float(getattr(target, target_field) or 0)
                actual = totals[actual_field]
                if expected <= 0:
                    continue
                ratios.append(round(min(actual, expected) / max(actual, expected), 4) if actual > 0 else 0.0)
            day_rate = round(sum(ratios) / len(ratios), 4) if ratios else None
            if totals["actual_calories"] < float(target.calories) * 0.7:
                anomalies.append({"type": "low_calorie_intake", "date": day.isoformat()})
            if totals["actual_protein_g"] < float(target.protein_g) * 0.6:
                anomalies.append({"type": "low_protein_intake", "date": day.isoformat()})
        else:
            day_rate = None
        daily.append({"date": day.isoformat(), "meal_count": len(day_logs), "completed_count": sum(bool(row.completed) for row in day_logs), "nutrition_total": totals, "achievement_rate": day_rate})
    achieved_days = [item for item in daily if item["achievement_rate"] is not None]
    achievement_rate = round(sum(item["achievement_rate"] for item in achieved_days) / len(achieved_days), 4) if achieved_days else None
    return {
        "target": {
            "id": target.id,
            "calories": target.calories,
            "protein_g": target.protein_g,
            "carbs_g": target.carbs_g,
            "fat_g": target.fat_g,
            "meals_per_day": target.meals_per_day,
        } if target else None,
        "logged_days": len(daily),
        "achievement_rate": achievement_rate,
        "daily": daily,
        "anomalies": anomalies,
    }


def _health_data_summary(session, uid: str, start: date, end: date) -> dict[str, Any]:
    """Summarize synced activity data without interpreting it medically."""
    start_at = datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc)
    end_at = datetime.combine(end, datetime.max.time(), tzinfo=timezone.utc)
    rows = session.scalars(
        select(HealthDataRecord)
        .where(
            HealthDataRecord.user_id == uid,
            HealthDataRecord.status == "active",
            HealthDataRecord.observed_at >= start_at,
            HealthDataRecord.observed_at <= end_at,
        )
        .order_by(HealthDataRecord.observed_at.asc(), HealthDataRecord.id.asc())
    ).all()
    by_type: dict[str, list[float]] = {}
    anomalies: list[dict[str, Any]] = []
    for row in rows:
        by_type.setdefault(row.data_type, []).append(float(row.value))
        try:
            flags = json.loads(row.anomaly_flags_json or "[]") if row.anomaly_flags_json else []
        except (TypeError, ValueError, json.JSONDecodeError):
            flags = []
        if isinstance(flags, list) and flags:
            anomalies.append({"type": "health_data_anomaly", "data_type": row.data_type, "observed_at": _iso(row.observed_at), "flags": [str(item) for item in flags]})
    def total(kind: str) -> float | None:
        values = by_type.get(kind, [])
        return round(sum(values), 2) if values else None
    def average(kind: str) -> float | None:
        values = by_type.get(kind, [])
        return round(sum(values) / len(values), 2) if values else None
    load = {
        "steps": total("steps"),
        "activity_calories": total("activity_calories"),
        "average_heart_rate_bpm": average("heart_rate_bpm"),
        "max_heart_rate_bpm": round(max(by_type["heart_rate_bpm"]), 2) if by_type.get("heart_rate_bpm") else None,
        "average_sleep_minutes": average("sleep_minutes"),
    }
    return {"record_count": len(rows), "by_type": {key: len(values) for key, values in by_type.items()}, "training_load": load, "anomalies": anomalies}


_BODY_FIELDS = (
    "weight_kg", "body_fat_pct", "waist_cm", "hip_cm", "chest_cm",
    "arm_cm", "thigh_cm", "calf_cm",
)


def _metric_values(row: BodyMetricRecord | None) -> dict[str, float | None]:
    """Return numeric measurements only; notes and other free text stay out of reviews."""
    if row is None:
        return {field: None for field in _BODY_FIELDS}
    values: dict[str, float | None] = {}
    for field in _BODY_FIELDS:
        value = getattr(row, field, None)
        values[field] = round(float(value), 3) if value is not None else None
    # Keep extensible circumference values available without trusting arbitrary
    # JSON content or copying notes into an agent response.
    try:
        extra = json.loads(row.circumferences_json or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        extra = {}
    if isinstance(extra, dict):
        for key, value in extra.items():
            key = str(key).strip()
            if not key or key in values or len(key) > 64:
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values[key] = round(float(value), 3)
    return values


def _body_metrics(
    session,
    uid: str,
    start: date,
    end: date,
    profile: FitnessProfile | None,
) -> dict[str, Any]:
    """Aggregate user-scoped body history into current, baseline and trends."""
    rows = session.scalars(
        select(BodyMetricRecord)
        .where(
            BodyMetricRecord.user_id == uid,
            BodyMetricRecord.measurement_date <= end,
        )
        .order_by(BodyMetricRecord.measurement_date.asc(), BodyMetricRecord.id.asc())
    ).all()
    health_rows = session.scalars(
        select(HealthDataRecord)
        .where(
            HealthDataRecord.user_id == uid,
            HealthDataRecord.status == "active",
            HealthDataRecord.observed_at <= datetime.combine(end, datetime.max.time(), tzinfo=timezone.utc),
        )
        .order_by(HealthDataRecord.observed_at.asc(), HealthDataRecord.id.asc())
    ).all()
    snapshots: dict[date, dict[str, float | None]] = {}
    for row in rows:
        snapshots.setdefault(row.measurement_date, {}).update(_metric_values(row))
    health_field_map = {
        "weight_kg": "weight_kg", "body_fat_pct": "body_fat_pct", "waist_cm": "waist_cm",
        "hip_cm": "hip_cm", "chest_cm": "chest_cm", "arm_cm": "arm_cm",
        "thigh_cm": "thigh_cm", "calf_cm": "calf_cm",
    }
    for row in health_rows:
        field = health_field_map.get(row.data_type)
        if field:
            snapshots.setdefault(row.observed_at.date(), {})[field] = round(float(row.value), 3)
    ordered_dates = sorted(snapshots)
    in_period_dates = [day for day in ordered_dates if start <= day <= end]
    latest_date = ordered_dates[-1] if ordered_dates else None
    baseline_date = next((day for day in reversed(ordered_dates) if day < start), None)
    if baseline_date is None and in_period_dates:
        # A first-ever measurement in the period is useful as a time series,
        # but must not be presented as a change from an unknown baseline.
        baseline_date = in_period_dates[0]

    current = dict(snapshots.get(latest_date, {})) if latest_date else {}
    for field in _BODY_FIELDS:
        current.setdefault(field, None)
    if latest_date is None and profile is not None:
        current.update({
            "weight_kg": profile.weight_kg,
            "body_fat_pct": profile.body_fat_pct,
        })
    base_values = dict(snapshots.get(baseline_date, {})) if baseline_date else {}
    for field in _BODY_FIELDS:
        base_values.setdefault(field, None)
    change: dict[str, float | None] = {}
    trend: dict[str, str] = {}
    for field in sorted(set(current) | set(base_values)):
        latest_value = current.get(field)
        base_value = base_values.get(field)
        if latest_value is None or base_value is None or latest_date == baseline_date:
            change[field] = None
            trend[field] = "insufficient"
            continue
        delta = round(float(latest_value) - float(base_value), 3)
        change[field] = delta
        trend[field] = "up" if delta > 0 else "down" if delta < 0 else "stable"

    series = [{"date": day.isoformat(), "values": snapshots[day]} for day in in_period_dates]
    history_available = bool(latest_date is not None and baseline_date is not None and latest_date != baseline_date)
    result: dict[str, Any] = {
        "current": {
            **current,
            "measurement_date": latest_date.isoformat() if latest_date else None,
            "recorded_at": _iso(rows[-1].updated_at) if rows else (_iso(health_rows[-1].updated_at) if health_rows else (_iso(profile.updated_at) if profile else None)),
        },
        "baseline": {
            **base_values,
            "measurement_date": baseline_date.isoformat() if baseline_date else None,
        },
        "change": change,
        "trend": trend,
        "series": series,
        "history_available": history_available,
    }
    if not ordered_dates:
        result["note"] = "当前档案没有体重或围度历史记录，暂无法计算周变化"
    elif not history_available:
        result["note"] = "当前只有一条可用体重或围度记录，暂无法计算周变化"
    return result


def _suggestions(training: dict[str, Any], nutrition: dict[str, Any], body: dict[str, Any]) -> list[str]:
    suggestions: list[str] = []
    completion = training.get("completion_rate")
    if completion is not None and completion < 0.7:
        suggestions.append("下周先固定 2 至 3 个可完成的训练时段，优先保证按计划完成。")
    elif completion is not None and completion >= 0.9:
        suggestions.append("保持当前训练节奏，下周只增加一个小幅进阶点并观察恢复情况。")
    if training.get("average_fatigue_rpe") is not None and training["average_fatigue_rpe"] >= 7.5:
        suggestions.append("主观疲劳偏高，下周安排恢复日并降低单次训练量；若持续不适，请咨询专业人士。")
    achievement = nutrition.get("achievement_rate")
    if achievement is not None and achievement < 0.7:
        suggestions.append("下周提前准备高蛋白和主食份量，减少临时选择带来的目标偏差。")
    if nutrition.get("target") and nutrition.get("logged_days", 0) < 4:
        suggestions.append("每天至少记录主要餐次，先提高记录完整度再调整目标。")
    if not body.get("history_available"):
        suggestions.append("下周同一时间记录体重和围度，建立可比较的趋势数据。")
    elif any(value in {"up", "down"} for value in (body.get("trend") or {}).values()):
        suggestions.append("下周继续在相近时间记录体重和围度，用连续趋势评估执行情况。")
    return suggestions or ["继续记录训练、饮食和主观感受，下周根据趋势做小幅调整。"]


def generate_weekly_review(uid: str, start_date: date | str, end_date: date | str) -> dict[str, Any]:
    uid = _uid(uid)
    start = _date(start_date)
    end = _date(end_date)
    if end < start:
        raise ValueError("end_date 不能早于 start_date")
    if (end - start).days > 6:
        raise ValueError("周复盘时间范围不能超过 7 天")
    db.init_db()
    with SessionLocal() as session:
        profile = session.scalar(select(FitnessProfile).where(FitnessProfile.user_id == uid))
        training = _training_summary(session, uid, start, end)
        nutrition = _nutrition_summary(session, uid, start, end)
        health_data = _health_data_summary(session, uid, start, end)
        body = _body_metrics(session, uid, start, end, profile)
        training["health_data"] = health_data["training_load"]
    result = {
        "period": {"start_date": start.isoformat(), "end_date": end.isoformat()},
        "training": training,
        "nutrition": nutrition,
        "body_metrics": body,
        "training_completion_rate": training["completion_rate"],
        "diet_target_attainment_rate": nutrition["achievement_rate"],
        "subjective_fatigue": training["average_fatigue_rpe"],
        "anomalies": training["anomalies"] + nutrition["anomalies"],
        "health_data": health_data,
        "suggestions": _suggestions(training, nutrition, body),
        "disclaimer": "这是基于记录的趋势复盘，不构成医疗诊断或治疗建议。",
    }
    # Keep retrieved facts separate from deterministic/generated suggestions.
    # Retrieval is best-effort and therefore cannot block a review with no
    # knowledge index or an unavailable embedding provider.
    try:
        from .knowledge_service import citations_for

        facts = citations_for(uid, ["训练恢复", "饮食目标", "安全提示"], top_k=6)
    except Exception:
        facts = []
    result["knowledge_facts"] = facts
    result["citations"] = facts
    _audit(uid, start, end)
    return result

"""Agent-facing fitness tools backed by the existing P0 services.

The tool registry injects the authenticated user id, validates the public JSON
schemas, enforces identity, and records an invocation trace. This module adds
an always-on metadata audit for these domain operations and never records
health values, free-text notes, credentials, or images.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from typing import Any

from app.agent.tool_registry import ToolError, tool
from app.fitness import service as profile_service
from app.fitness import workout_service, nutrition_service
from app.fitness import review as review_service
from app.fitness.nutrition_schemas import MealLogCreate, MealPlanGenerateRequest
from app.fitness.workout_schemas import WorkoutPlanGenerateRequest, WorkoutSetLogCreate

from .safety import FitnessSafetyBlocked, assess, record_event


def _audit(uid: str, action: str, key: str = "", *, status: str = "completed", category: str = "") -> None:
    """Write metadata-only audit evidence; never persist raw input or keys."""
    try:
        from app.agent.harness.traces import record_step

        digest = hashlib.sha256(str(key or "").encode("utf-8")).hexdigest()[:16] if key else ""
        record_step(
            thread_id=f"fitness-agent:{action}",
            user_id=uid,
            intent="fitness_agent",
            tool=action,
            params={"idempotency_digest": digest, "safety_category": category},
            result_summary="fitness agent operation completed",
            detail={"status": status},
        )
    except Exception:
        # The domain operation must not fail because telemetry is unavailable.
        return


def _key(value: str, *, required: bool = False) -> str:
    key = str(value or "").strip()
    if required and not key:
        raise ToolError("idempotency_required", "写入操作需要幂等键。")
    if len(key) > 128:
        raise ToolError("schema_validation", "幂等键不能超过 128 个字符。")
    return key


def _date(value: str | None, *, field: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ToolError("schema_validation", f"{field} 必须是 YYYY-MM-DD。") from exc


def _model(cls, payload: dict[str, Any]):
    try:
        return cls(**payload)
    except Exception as exc:
        raise ToolError("schema_validation", "提供的信息不符合健身数据格式。") from exc


def _safe_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ToolError:
        raise
    except Exception as exc:
        from app.data_access import NotFound

        if isinstance(exc, NotFound):
            raise ToolError("not_found", "没有找到当前账号下的记录。") from exc
        if isinstance(exc, ValueError):
            raise ToolError("validation_error", str(exc)) from exc
        raise


def _safety(text: str | None, uid: str, action: str, key: str, *, block: bool) -> dict[str, Any] | None:
    safety_text = text
    if action == "fitness.nutrition.checkin.safety":
        safety_text = re.sub(r"\d+(?:\.\d+)?\s*(?:千卡|大卡|kcal|cal|克|g)\b", "", str(text or ""), flags=re.I)
    decision = assess(safety_text, strict=block)
    if not decision.category:
        return None
    record_event(uid, action, decision)
    payload = {**decision.as_dict(), "next_steps": ["停止当前训练或饮食方案生成", "如有急性或严重症状，及时联系急救或就医", "需要方案时先取得专业人士意见"]}
    if block:
        # Safety refusals can still cite the operator-managed knowledge base.
        # Retrieval is best effort and only returns source metadata/snippets;
        # the original request and health details never enter the exception.
        try:
            from app.fitness.knowledge_service import citations_for

            facts = citations_for(uid, "安全提示", top_k=3)
        except Exception:
            facts = []
        error = FitnessSafetyBlocked(decision)
        error.detail.update({"knowledge_facts": facts, "citations": facts})
        raise error
    _audit(uid, action, key, status="noted", category=decision.category)
    return payload


def _model_enrichment(review: dict[str, Any]) -> dict[str, Any]:
    """Use the configured gateway for optional wording, with a safe fallback."""
    try:
        from app.gateway import llm_gateway

        tier = llm_gateway.route("summary")
        if not llm_gateway.has_llm(tier, task="summary"):
            return {"mode": "mock", "summary": ""}
        safe_payload = {
            "training": review.get("training", {}),
            "nutrition": review.get("nutrition", {}),
            "fatigue": review.get("fatigue", {}),
            "anomalies": review.get("anomalies", []),
            "suggestions": review.get("suggestions", []),
        }
        result = llm_gateway.chat_json(
            "你是健身记录复盘助手。只根据给定记录写一段简短、可执行、非医疗的总结。"
            "不要诊断、不要调整药物、不要提出极端节食或危险训练。返回 JSON：{\"summary\":\"...\"}。",
            json.dumps(safe_payload, ensure_ascii=False),
            task="summary",
            fallback={},
            timeout=8,
            max_tokens=300,
        )
        summary = result.get("summary") if isinstance(result, dict) else None
        if isinstance(summary, str) and summary.strip() and len(summary) <= 1200:
            return {"mode": "model", "summary": summary.strip()}
    except Exception:
        # Upstream errors are deliberately not returned to the user or audit.
        pass
    return {"mode": "mock", "summary": ""}


@tool(
    "fitness.profile.read",
    description="读取当前账号的健身档案、健康约束和目标引用。",
    when_to_use="用户询问自己的健身档案、禁忌或目标时使用。",
    when_not_to_use="不得读取或猜测其他账号档案。",
    params_schema={"type": "object", "properties": {"idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="read",
    timeout=10,
    tags=["fitness", "profile", "read"],
)
def read_profile(user_id: str, idempotency_key: str) -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    result = _safe_call(profile_service.get_profile, user_id)
    result = {
        **result,
        "goals": _safe_call(profile_service.list_goals, user_id),
        "body_metrics": _safe_call(profile_service.list_body_metrics, user_id),
    }
    _audit(user_id, "fitness.profile.read", key)
    return result


@tool(
    "fitness.workout.plan.read",
    description="读取当前账号的训练计划，支持按计划或当前生效计划读取。",
    when_to_use="用户询问自己的训练计划、训练日或动作处方时使用。",
    when_not_to_use="不得读取其他账号的计划。",
    params_schema={"type": "object", "properties": {"plan_id": {"type": "integer", "minimum": 1}, "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="read",
    timeout=15,
    tags=["fitness", "workout", "read"],
)
def read_workout_plan(user_id: str, idempotency_key: str, plan_id: int | None = None) -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    if plan_id is not None:
        result = _safe_call(workout_service.get_plan, user_id, plan_id)
    else:
        try:
            result = _safe_call(workout_service.get_current_plan, user_id)
        except ToolError as exc:
            if exc.code != "not_found":
                raise
            result = {"plans": _safe_call(workout_service.list_plans, user_id)}
    _audit(user_id, "fitness.workout.plan.read", key)
    return result if "plans" in result else {"plan": result}


@tool(
    "fitness.workout.plan.generate",
    description="按当前账号档案和目标生成训练计划草案，需确认后才会成为正式计划。",
    when_to_use="用户明确要求生成或制定训练计划时使用。",
    when_not_to_use="涉及伤病、严重不适、危险训练、药物或疾病时停止生成并建议专业咨询。",
    params_schema={"type": "object", "properties": {
        "title": {"type": ["string", "null"], "maxLength": 160},
        "goal_type": {"type": ["string", "null"], "enum": ["fat_loss", "muscle_gain", "strength", "fitness", "recovery", "maintenance", "other", None]},
        "cycle_weeks": {"type": "integer", "minimum": 1, "maximum": 52},
        "start_date": {"type": ["string", "null"], "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
        "end_date": {"type": ["string", "null"], "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
        "request_context": {"type": "string", "maxLength": 2000},
        "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
    }, "required": ["idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="self_write",
    timeout=25,
    tags=["fitness", "workout", "plan", "generate", "write"],
)
def generate_workout_plan(
    user_id: str,
    idempotency_key: str,
    title: str | None = None,
    goal_type: str | None = None,
    cycle_weeks: int = 1,
    start_date: str | None = None,
    end_date: str | None = None,
    request_context: str = "",
) -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    _safety(request_context, user_id, "fitness.workout.plan.generate.safety", key, block=True)
    payload = _model(WorkoutPlanGenerateRequest, {
        "user_id": user_id,
        "title": title,
        "goal_type": goal_type,
        "cycle_weeks": cycle_weeks,
        "start_date": _date(start_date, field="start_date"),
        "end_date": _date(end_date, field="end_date"),
        "idempotency_key": key,
    })
    result = _safe_call(workout_service.generate_plan, user_id, payload)
    _audit(user_id, "fitness.workout.plan.generate", key)
    return {"draft": result, "status": "draft", "needs_confirmation": True}


@tool(
    "fitness.workout.checkin.record",
    description="记录当前账号的一组训练完成情况。",
    when_to_use="用户完成训练动作并希望记录组数、次数、重量或主观疲劳时使用。",
    when_not_to_use="不得替用户诊断伤病或为他人记录训练。",
    params_schema={"type": "object", "properties": {"session_id": {"type": "integer", "minimum": 1}, "exercise_id": {"type": "integer", "minimum": 1}, "set_number": {"type": "integer", "minimum": 1}, "prescription_id": {"type": ["integer", "null"], "minimum": 1}, "completed": {"type": "boolean"}, "reps": {"type": ["integer", "null"], "minimum": 1}, "duration_seconds": {"type": ["integer", "null"], "minimum": 1}, "weight_kg": {"type": ["number", "null"], "minimum": 0}, "rpe": {"type": ["number", "null"], "minimum": 0, "maximum": 10}, "notes": {"type": "string", "maxLength": 2000}, "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["session_id", "exercise_id", "set_number", "idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="self_write",
    timeout=15,
    tags=["fitness", "workout", "checkin", "write"],
)
def record_workout_checkin(user_id: str, session_id: int, exercise_id: int, set_number: int, idempotency_key: str, prescription_id: int | None = None, completed: bool = True, reps: int | None = None, duration_seconds: int | None = None, weight_kg: float | None = None, rpe: float | None = None, notes: str = "") -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    safety_notice = _safety(notes, user_id, "fitness.workout.checkin.safety", key, block=False)
    payload = _model(WorkoutSetLogCreate, {"exercise_id": exercise_id, "prescription_id": prescription_id, "set_number": set_number, "completed": completed, "reps": reps, "duration_seconds": duration_seconds, "weight_kg": weight_kg, "rpe": rpe, "notes": notes, "idempotency_key": key})
    result, replay = _safe_call(workout_service.log_set, user_id, session_id, payload)
    _audit(user_id, "fitness.workout.checkin.record", key, status="replay" if not replay else "completed")
    return {"checkin": result, "idempotent_replay": not replay, **({"safety_notice": safety_notice} if safety_notice else {})}


@tool(
    "fitness.nutrition.target.read",
    description="读取当前账号的饮食目标和历史版本。",
    when_to_use="用户询问每日热量、蛋白质、碳水、脂肪、餐次或忌口时使用。",
    when_not_to_use="不得读取其他账号饮食目标，不提供医疗诊断。",
    params_schema={"type": "object", "properties": {"idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="read",
    timeout=10,
    tags=["fitness", "nutrition", "read"],
)
def read_nutrition_target(user_id: str, idempotency_key: str) -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    targets = _safe_call(nutrition_service.list_targets, user_id)
    _audit(user_id, "fitness.nutrition.target.read", key)
    return {"targets": targets, "current": next((item for item in targets if item.get("status") == "active"), None)}


@tool(
    "fitness.nutrition.recipe.read",
    description="读取当前账号某日的单日食谱。",
    when_to_use="用户询问某天早餐、午餐、晚餐或加餐安排时使用。",
    when_not_to_use="不得读取其他账号的食谱。",
    params_schema={"type": "object", "properties": {"plan_date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}, "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["plan_date", "idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="read",
    timeout=15,
    tags=["fitness", "nutrition", "recipe", "read"],
)
def read_daily_recipe(user_id: str, plan_date: str, idempotency_key: str) -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    day = _date(plan_date, field="plan_date")
    from app import db

    db.init_db()
    from app.fitness.nutrition_models import MealPlan
    from app.data_access.session import SessionLocal
    from sqlalchemy import select

    with SessionLocal() as session:
        row = session.scalar(select(MealPlan).where(MealPlan.user_id == user_id, MealPlan.plan_date == day).order_by(MealPlan.id.desc()))
        if row is None:
            raise ToolError("not_found", "该日期没有当前账号的食谱。")
        result = nutrition_service._plan_dict(session, row)
    _audit(user_id, "fitness.nutrition.recipe.read", key)
    return {"recipe": result}


@tool(
    "fitness.nutrition.recipe.generate",
    description="按当前账号饮食目标和忌口生成单日食谱草案；不会自动替用户确认长期方案。",
    when_to_use="用户明确要求生成某日食谱时使用。",
    when_not_to_use="涉及伤病、严重不适、极端节食、药物或疾病时停止生成并建议专业咨询。",
    params_schema={"type": "object", "properties": {"plan_date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}, "meal_types": {"type": "array", "items": {"type": "string"}, "maxItems": 4}, "target_id": {"type": ["integer", "null"], "minimum": 1}, "request_context": {"type": "string", "maxLength": 2000}, "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["plan_date", "idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="self_write",
    timeout=20,
    tags=["fitness", "nutrition", "recipe", "write"],
)
def generate_daily_recipe(user_id: str, plan_date: str, idempotency_key: str, meal_types: list[str] | None = None, target_id: int | None = None, request_context: str = "") -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    _safety(request_context, user_id, "fitness.nutrition.recipe.generate.safety", key, block=True)
    day = _date(plan_date, field="plan_date")
    payload = _model(MealPlanGenerateRequest, {"user_id": user_id, "plan_date": day, "target_id": target_id, "meal_types": meal_types or ["breakfast", "lunch", "dinner", "snack"], "source": "agent", "idempotency_key": key})
    result = _safe_call(nutrition_service.generate_plan, user_id, payload)
    _audit(user_id, "fitness.nutrition.recipe.generate", key)
    return {"draft": result, "status": "draft", "needs_confirmation": True}


@tool(
    "fitness.nutrition.checkin.record",
    description="记录当前账号某餐的实际摄入和完成状态。",
    when_to_use="用户完成一餐并希望记录实际摄入时使用。",
    when_not_to_use="不得替用户判断疾病或药物影响。",
    params_schema={"type": "object", "properties": {"log_date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}, "meal_type": {"type": "string", "enum": ["breakfast", "lunch", "dinner", "snack"]}, "meal_plan_id": {"type": ["integer", "null"], "minimum": 1}, "meal_id": {"type": ["integer", "null"], "minimum": 1}, "actual_calories": {"type": ["number", "null"], "minimum": 0}, "actual_protein_g": {"type": ["number", "null"], "minimum": 0}, "actual_carbs_g": {"type": ["number", "null"], "minimum": 0}, "actual_fat_g": {"type": ["number", "null"], "minimum": 0}, "portion_grams": {"type": ["number", "null"], "exclusiveMinimum": 0}, "image_ref": {"type": ["string", "null"], "maxLength": 512}, "notes": {"type": "string", "maxLength": 1000}, "completed": {"type": "boolean"}, "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["log_date", "meal_type", "idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="self_write",
    timeout=15,
    tags=["fitness", "nutrition", "checkin", "write"],
)
def record_nutrition_checkin(user_id: str, log_date: str, meal_type: str, idempotency_key: str, meal_plan_id: int | None = None, meal_id: int | None = None, actual_calories: float | None = None, actual_protein_g: float | None = None, actual_carbs_g: float | None = None, actual_fat_g: float | None = None, portion_grams: float | None = None, image_ref: str | None = None, notes: str = "", completed: bool = True) -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    safety_notice = _safety(notes, user_id, "fitness.nutrition.checkin.safety", key, block=False)
    day = _date(log_date, field="log_date")
    payload = _model(MealLogCreate, {"user_id": user_id, "log_date": day, "meal_type": meal_type, "meal_plan_id": meal_plan_id, "meal_id": meal_id, "actual_calories": actual_calories, "actual_protein_g": actual_protein_g, "actual_carbs_g": actual_carbs_g, "actual_fat_g": actual_fat_g, "portion_grams": portion_grams, "image_ref": image_ref, "notes": notes, "completed": completed, "source": "user", "idempotency_key": key})
    result, replay = _safe_call(nutrition_service.create_log, user_id, payload)
    _audit(user_id, "fitness.nutrition.checkin.record", key, status="replay" if not replay else "completed")
    return {"checkin": result, "idempotent_replay": not replay, **({"safety_notice": safety_notice} if safety_notice else {})}


@tool(
    "fitness.weekly_review.generate",
    description="汇总当前账号最近一周训练、饮食、疲劳和可用身体指标，生成下周可执行建议。",
    when_to_use="用户要求周复盘、训练饮食总结或下周建议时使用。",
    when_not_to_use="出现伤病、严重不适、极端饮食、危险训练、药物或疾病风险时停止具体方案生成。",
    params_schema={"type": "object", "properties": {"start_date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}, "end_date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"}, "request_context": {"type": "string", "maxLength": 2000}, "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128}}, "required": ["idempotency_key"], "additionalProperties": False},
    return_schema={"type": "object"},
    risk_level="read",
    timeout=30,
    tags=["fitness", "review", "read"],
)
def generate_weekly_review(user_id: str, idempotency_key: str, start_date: str | None = None, end_date: str | None = None, request_context: str = "") -> dict[str, Any]:
    key = _key(idempotency_key, required=True)
    decision = assess(request_context, strict=False)
    if decision.category:
        record_event(user_id, "fitness.weekly_review.generate", decision)
        payload = {**decision.as_dict(), "next_steps": ["停止当前训练或饮食方案生成", "如有急性或严重症状，及时联系急救或就医", "需要方案时先取得专业人士意见"]}
        return {"review": None, "safety": payload}
    end = _date(end_date, field="end_date") or date.today()
    start = _date(start_date, field="start_date") or (end - timedelta(days=6))
    if start > end:
        raise ToolError("schema_validation", "start_date 不能晚于 end_date。")
    try:
        review = _safe_call(review_service.generate_weekly_review, user_id, start, end)
    except Exception as exc:
        if isinstance(exc, ToolError):
            raise
        raise ToolError("validation_error", str(exc)) from exc
    review["generation"] = _model_enrichment(review)
    _audit(user_id, "fitness.weekly_review.generate", key)
    return {"review": review}

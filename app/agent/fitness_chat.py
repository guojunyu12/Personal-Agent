"""Chat adapters for the registered fitness tools.

The model only selects a registered tool name. This module is the bounded
adapter that turns the current user message into a small, validated argument
set and executes the tool through the normal registry. When no model is
configured, a conservative keyword selector keeps the same path available in
mock mode; it never invents a user id or credentials.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from typing import Any

from app.agent import tool_registry
from app.data_access import user_scope


FITNESS_TOOLS = frozenset(
    {
        "fitness.profile.read",
        "fitness.workout.plan.read",
        "fitness.workout.plan.generate",
        "fitness.workout.checkin.record",
        "fitness.nutrition.target.read",
        "fitness.nutrition.recipe.read",
        "fitness.nutrition.recipe.generate",
        "fitness.nutrition.checkin.record",
        "fitness.weekly_review.generate",
    }
)


def heuristic_tool(message: str) -> str | None:
    """Select only obvious fitness requests for the no-model path."""
    text = str(message or "").strip().lower()
    if not text:
        return None
    if any(token in text for token in ("周复盘", "周总结", "本周复盘", "下周建议", "一周复盘")):
        return "fitness.weekly_review.generate"
    if any(token in text for token in ("训练打卡", "训练记录", "完成训练", "做完训练")):
        return "fitness.workout.checkin.record"
    if any(token in text for token in ("饮食打卡", "吃饭打卡", "早餐打卡", "午餐打卡", "晚餐打卡", "加餐打卡")):
        return "fitness.nutrition.checkin.record"
    if (("食谱" in text or "菜单" in text) and any(token in text for token in ("生成", "安排", "制定", "推荐"))) or "今天吃什么" in text:
        return "fitness.nutrition.recipe.generate"
    if any(token in text for token in ("食谱", "菜单", "早餐吃什么", "午餐吃什么", "晚餐吃什么")):
        return "fitness.nutrition.recipe.read"
    if any(token in text for token in ("饮食目标", "营养目标", "每日营养", "热量目标", "蛋白质目标", "碳水目标", "脂肪目标")):
        return "fitness.nutrition.target.read"
    if ("训练计划" in text or "健身计划" in text) and any(token in text for token in ("生成", "制定", "安排")):
        return "fitness.workout.plan.generate"
    if any(token in text for token in ("健身档案", "身体档案", "我的体重", "身高", "围度", "健身禁忌")):
        return "fitness.profile.read"
    if any(token in text for token in ("训练计划", "训练安排", "安排训练", "训练方案", "动作处方", "健身计划")):
        return "fitness.workout.plan.read"
    return None


def _key(user_id: str, tool: str, message: str, thread_id: str) -> str:
    digest = hashlib.sha256(
        f"{user_id}\x00{tool}\x00{thread_id}\x00{message}".encode("utf-8")
    ).hexdigest()
    return f"chat-{digest[:48]}"


def _date_from(message: str, default: date | None = None) -> date:
    match = re.search(r"(20\d{2})[-年/](\d{1,2})[-月/](\d{1,2})日?", message or "")
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            pass
    return default or date.today()


def _meal_type(message: str) -> str:
    text = (message or "").lower()
    for token, value in (("早餐", "breakfast"), ("午餐", "lunch"), ("晚餐", "dinner"), ("加餐", "snack"), ("夜宵", "snack")):
        if token in text:
            return value
    return "snack"


def _number(message: str, patterns: tuple[str, ...]) -> float | None:
    for pattern in patterns:
        match = re.search(pattern, message or "", re.I)
        if match:
            try:
                return float(match.group(1))
            except (TypeError, ValueError):
                return None
    return None


def _args(user_id: str, tool: str, message: str, thread_id: str) -> dict[str, Any] | None:
    key = _key(user_id, tool, message, thread_id)
    if tool in {"fitness.profile.read", "fitness.workout.plan.read", "fitness.nutrition.target.read"}:
        return {"idempotency_key": key}
    if tool == "fitness.nutrition.recipe.read":
        return {"plan_date": _date_from(message).isoformat(), "idempotency_key": key}
    if tool == "fitness.nutrition.recipe.generate":
        return {
            "plan_date": _date_from(message).isoformat(),
            "request_context": message[:2000],
            "idempotency_key": key,
        }
    if tool == "fitness.workout.plan.generate":
        start = _date_from(message)
        cycle = int(_number(message, (r"(\d+)\s*(?:周|weeks?)",)) or 1)
        return {
            "cycle_weeks": max(1, min(cycle, 52)),
            "start_date": start.isoformat(),
            "request_context": message[:2000],
            "idempotency_key": key,
        }
    if tool == "fitness.weekly_review.generate":
        end = _date_from(message)
        return {
            "start_date": (end - timedelta(days=6)).isoformat(),
            "end_date": end.isoformat(),
            "request_context": message[:2000],
            "idempotency_key": key,
        }
    if tool == "fitness.nutrition.checkin.record":
        safe_notes = re.sub(r"\d+(?:\.\d+)?\s*(?:千卡|大卡|kcal|cal|克|g)\b", "", message, flags=re.I)
        return {
            "log_date": _date_from(message).isoformat(),
            "meal_type": _meal_type(message),
            "actual_calories": _number(message, (r"(\d+(?:\.\d+)?)\s*(?:千卡|大卡|kcal|cal)",)),
            "actual_protein_g": _number(message, (r"蛋白质\s*(\d+(?:\.\d+)?)\s*g?", r"protein\s*(\d+(?:\.\d+)?)\s*g")),
            "portion_grams": _number(message, (r"(\d+(?:\.\d+)?)\s*(?:克|g)",)),
            "notes": safe_notes[:1000],
            "completed": True,
            "idempotency_key": key,
        }
    if tool == "fitness.workout.checkin.record":
        session_id = _number(message, (r"session[_\s-]*id\s*[=:：]?\s*(\d+)", r"训练会话\s*(\d+)"))
        exercise_id = _number(message, (r"exercise[_\s-]*id\s*[=:：]?\s*(\d+)", r"动作\s*(\d+)"))
        set_number = _number(message, (r"(?:set|组)\s*[=:：]?\s*(\d+)",))
        if not session_id or not exercise_id or not set_number:
            return None
        return {
            "session_id": int(session_id),
            "exercise_id": int(exercise_id),
            "set_number": int(set_number),
            "reps": int(_number(message, (r"(?:reps|次数)\s*[=:：]?\s*(\d+)",)) or 0) or None,
            "duration_seconds": int(_number(message, (r"(?:duration|时长)\s*[=:：]?\s*(\d+)",)) or 0) or None,
            "weight_kg": _number(message, (r"(?:weight|重量)\s*[=:：]?\s*(\d+(?:\.\d+)?)",)),
            "rpe": _number(message, (r"rpe\s*[=:：]?\s*(\d+(?:\.\d+)?)",)),
            "notes": message[:2000],
            "idempotency_key": key,
        }
    return None


def respond(user_id: str, tool: str, message: str, *, thread_id: str = "") -> dict[str, Any]:
    """Invoke a selected fitness tool with trusted identity and bounded args."""
    if tool not in FITNESS_TOOLS:
        return {"tool": tool, "messages": [{"role": "assistant", "content": "这个健身操作暂不支持。"}]}
    # The HTTP chat path can execute a selected tool without entering the
    # LangGraph node, so repeat the domain safety gate here as a defense in
    # depth. Only category/severity metadata is recorded.
    from app.fitness.safety import assess, record_event

    safety_text = message
    # Numeric nutrition fields describe actual intake; they are not by
    # themselves an extreme-diet request. Keep explicit risk words visible.
    if tool == "fitness.nutrition.checkin.record":
        safety_text = re.sub(r"\d+(?:\.\d+)?\s*(?:千卡|大卡|kcal|cal|克|g)\b", "", safety_text, flags=re.I)
    decision = assess(safety_text, strict=True)
    if decision.category:
        record_event(user_id, f"fitness.chat.{tool}.safety", decision)
        safety = {
            **decision.as_dict(),
            "next_steps": ["停止当前训练或饮食方案生成", "如有急性或严重症状，及时联系急救或就医", "需要方案时先取得专业人士意见"],
        }
        try:
            from app.fitness.knowledge_service import citations_for
            facts = citations_for(user_id, "安全提示", top_k=3)
        except Exception:
            facts = []
        safety["knowledge_facts"] = facts
        safety["citations"] = facts
        return {
            "tool": tool,
            "safety": safety,
            "messages": [{"role": "assistant", "content": decision.message}],
        }
    args = _args(user_id, tool, message, thread_id)
    if args is None:
        return {
            "tool": tool,
            "messages": [{"role": "assistant", "content": "请补充训练会话 ID、动作 ID 和组数，我再记录训练打卡。"}],
        }
    try:
        with user_scope(user_id):
            result = tool_registry.invoke_tool(tool, args, {"user_id": user_id, "thread_id": thread_id, "raise_errors": True})
    except Exception as exc:
        code = getattr(exc, "code", "")
        if code == "fitness_safety_blocked":
            message_text = str(exc)
        elif code == "not_found":
            message_text = "没有找到当前账号下对应的健身记录。"
        elif code in {"schema_validation", "validation_error", "idempotency_required"}:
            message_text = "健身记录信息不完整或格式不正确，请补充后重试。"
        else:
            message_text = "健身工具暂时未完成，请稍后重试。"
        return {"tool": tool, "error": code or type(exc).__name__, "messages": [{"role": "assistant", "content": message_text}]}
    if isinstance(result, dict) and result.get("status") == "unknown":
        text = "结果尚未确认，请到健身记录中查看，不要重复提交。"
    elif isinstance(result, dict) and result.get("review") is None and result.get("safety"):
        text = str(result["safety"].get("message") or "检测到安全风险，请先咨询专业人士。")
    else:
        text = {
            "fitness.profile.read": "已读取你的健身档案。",
            "fitness.workout.plan.read": "已读取你的训练计划。",
            "fitness.workout.plan.generate": "已生成训练计划草案，请确认后再采用。",
            "fitness.nutrition.target.read": "已读取你的饮食目标。",
            "fitness.nutrition.recipe.read": "已读取当天食谱。",
            "fitness.nutrition.recipe.generate": "已生成食谱草案，请确认后再采用。",
            "fitness.nutrition.checkin.record": "已记录饮食打卡。",
            "fitness.workout.checkin.record": "已记录训练打卡。",
            "fitness.weekly_review.generate": "已生成本周训练饮食复盘。",
        }.get(tool, "已完成健身操作。")
    return {"tool": tool, "result": result, "messages": [{"role": "assistant", "content": text}]}

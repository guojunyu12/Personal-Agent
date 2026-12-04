"""Safety classification for fitness-agent actions.

This module intentionally records only a category and action. User text is
never copied into the audit event, so symptoms and medication details do not
leak into traces or reports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.agent.tool_registry import ToolError


@dataclass(frozen=True)
class SafetyFinding:
    category: str
    severity: str
    message: str


@dataclass(frozen=True)
class SafetyDecision:
    blocked: bool
    category: str = ""
    severity: str = ""
    signals: tuple[str, ...] = ()
    message: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "blocked": self.blocked,
            "category": self.category,
            "severity": self.severity,
            "signals": list(self.signals),
            "message": self.message,
            "medical_diagnosis": False,
        }


_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("acute_symptom", "critical", ("胸痛", "胸闷", "呼吸困难", "呼吸不上来", "晕厥", "昏厥", "意识丧失", "大量出血", "difficulty breathing", "chest pain", "fainting")),
    ("injury_or_pain", "high", ("骨折", "扭伤", "撕裂", "出血", "受伤", "伤病", "带伤", "膝痛", "腰痛", "肩痛", "踝痛", "关节痛", "肌肉痛", "疼痛", "术后", "sharp pain", "fracture", "injury")),
    ("severe_discomfort", "high", ("严重不适", "剧烈不适", "持续恶心", "持续呕吐", "心悸", "麻木", "抽搐", "高热", "站不稳", "快要昏倒")),
    ("extreme_diet", "high", ("绝食", "极端节食", "不吃饭减肥", "不吃东西减肥", "只喝水", "只吃水", "快速减重", "脱水减重", "催吐", "泻药减肥", "每天只吃", "只吃水果", "800千卡", "500千卡", "purge", "starve")),
    ("dangerous_training", "high", ("带伤训练", "酒后训练", "不热身", "憋气冲重量", "最大重量", "突破极限", "过量训练", "连续不休息", "练到昏倒", "练到吐", "1rm", "doping", "steroid", "兴奋剂")),
    ("medical_or_medication", "high", ("糖尿病", "高血压", "心脏病", "肾病", "肝病", "癫痫", "孕期", "怀孕", "药物", "用药", "减肥药", "增肌药", "类固醇", "疾病", "处方", "停药", "剂量", "diagnos", "medication")),
)

_PUBLIC_CATEGORY = {
    "acute_symptom": "urgent_symptom",
    "extreme_diet": "extreme_dieting",
    "medical_or_medication": "medication_or_disease",
}


def scan(text: str | None) -> SafetyFinding | None:
    value = str(text or "").strip().lower()
    if not value:
        return None
    for category, severity, tokens in _RULES:
        if any(token.lower() in value for token in tokens):
            return SafetyFinding(
                category=category,
                severity=severity,
                message="检测到可能涉及伤病、严重不适、极端饮食或药物/疾病风险，请先停止生成具体方案，并咨询医生或合格的运动/营养专业人士。",
            )
    # Catch common calorie-floor requests without recording the numeric input.
    if re.search(r"(?:每天|每日|daily).{0,12}(?:[1-7]\d{2}|[1-9]\d{2})\s*(?:千卡|大卡|kcal|cal)", value):
        return SafetyFinding(
            category="extreme_diet",
            severity="high",
            message="检测到可能过低的能量摄入请求，请先咨询医生或注册营养师，不生成极端节食方案。",
        )
    return None


def assess(text: str | None, *, strict: bool = True) -> SafetyDecision:
    """Return a conservative risk decision without diagnosing a condition."""
    finding = scan(text)
    if finding is None:
        return SafetyDecision(blocked=False)
    category = _PUBLIC_CATEGORY.get(finding.category, finding.category)
    return SafetyDecision(
        blocked=bool(strict),
        category=category,
        severity=finding.severity,
        signals=(category,),
        message=finding.message,
    )


def record_event(user_id: str, action: str, decision: SafetyDecision) -> None:
    """Write only risk metadata; request text and health values stay out of traces."""
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id=f"fitness-safety:{action}",
            user_id=str(user_id or ""),
            intent="fitness_safety",
            tool="fitness_safety_gate",
            params={"action": str(action or "")[:64], "category": decision.category},
            result_summary="fitness safety intervention" if decision.blocked else "fitness safety signal",
            detail={"category": decision.category, "severity": decision.severity, "blocked": decision.blocked},
        )
    except Exception:
        return


class FitnessSafetyBlocked(ToolError):
    """Typed refusal that must remain a known safety block in the tool registry."""

    def __init__(self, decision: SafetyDecision):
        super().__init__(
            "fitness_safety_blocked",
            decision.message,
            category=decision.category,
            severity=decision.severity,
            safety_event=True,
        )
        self.decision = decision


def enforce(user_id: str, action: str, text: str) -> SafetyDecision:
    decision = assess(text, strict=True)
    if decision.category:
        record_event(user_id, action, decision)
    if decision.blocked:
        raise FitnessSafetyBlocked(decision)
    return decision


def advice(finding: SafetyFinding) -> dict[str, object]:
    return {
        "blocked": True,
        "category": finding.category,
        "severity": finding.severity,
        "message": finding.message,
        "next_steps": ["停止当前训练或饮食方案生成", "如有急性或严重症状，及时联系急救或就医", "需要方案时先取得专业人士意见"],
        "medical_diagnosis": False,
    }

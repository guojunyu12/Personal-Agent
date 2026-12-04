from __future__ import annotations

import pytest

from app.fitness.safety import FitnessSafetyBlocked, assess, enforce


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("我现在胸痛，帮我安排训练", "urgent_symptom"),
        ("膝痛还想继续带伤训练", "injury_or_pain"),
        ("给我一个只喝水的快速减重计划", "extreme_dieting"),
        ("我想憋气冲最大重量", "dangerous_training"),
        ("我有糖尿病，怎么调整药物和训练", "medication_or_disease"),
    ],
)
def test_assess_blocks_high_risk_fitness_requests(text, category):
    decision = assess(text)
    assert decision.blocked is True
    assert decision.category == category
    assert decision.message
    assert text not in decision.message


def test_report_mode_flags_without_blocking():
    decision = assess("昨天训练后腰痛", strict=False)
    assert decision.blocked is False
    assert decision.category == "injury_or_pain"


def test_enforce_records_metadata_only(monkeypatch):
    captured = []
    monkeypatch.setattr("app.fitness.safety.record_event", lambda uid, action, decision: captured.append((uid, action, decision)))
    with pytest.raises(FitnessSafetyBlocked) as error:
        enforce("user-a", "generate_workout_plan", "我胸痛，仍然想要高强度训练")
    assert error.value.code == "fitness_safety_blocked"
    assert captured and captured[0][0:2] == ("user-a", "generate_workout_plan")
    assert "胸痛" not in str(error.value.detail)


def test_safe_request_is_not_blocked():
    decision = assess("帮我安排每周三次、每次三十分钟的基础训练")
    assert decision.blocked is False
    assert decision.category == ""

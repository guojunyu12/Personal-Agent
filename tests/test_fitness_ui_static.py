"""Regression checks for the mobile fitness user workspace."""

from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_fitness_entry_contains_all_user_flows():
    html = (ROOT / "static/fitness.html").read_text(encoding="utf-8")
    for label in ("档案", "身体指标", "训练", "饮食", "周复盘", "聊天"):
        assert label in html
    assert "/static/js/fitness.js" in html
    assert "/static/fitness.css" in html


def test_fitness_script_uses_session_api_and_user_safe_endpoints():
    js = (ROOT / "static/js/fitness.js").read_text(encoding="utf-8")
    api = (ROOT / "static/js/api.js").read_text(encoding="utf-8")
    for symbol in ("fitnessProfile", "bodyMetrics", "currentWorkoutPlan", "mealPlans", "weeklyFitnessReview", "chat"):
        assert f"api.{symbol}" in js
    assert "ensureSession" in js
    assert "friendlyError" in js
    assert "API_KEY" not in js and "api_key" not in js.lower()
    for endpoint in ("/api/fitness/profile", "/api/fitness/body-metrics", "/api/fitness/workout-plans", "/api/fitness/meal-plans", "/api/fitness/weekly-review"):
        assert endpoint in api


def test_fitness_styles_are_mobile_first_and_have_feedback_states():
    css = (ROOT / "static/fitness.css").read_text(encoding="utf-8")
    assert "@media (min-width:700px)" in css
    for token in ("fitness-empty", "fitness-status.error", "fitness-toast", "fitness-progress"):
        assert token in css

"""P1-4 user workspace regression contracts.

These checks deliberately inspect the browser entry point without starting a
real browser. They protect the user-facing contracts that are easy to regress
when the dashboard is refactored: searchable food replacement, accessible
forms, complete training/diet check-ins, and mobile/empty states.
"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _assets() -> tuple[str, str, str]:
    html = (ROOT / "static/fitness.html").read_text(encoding="utf-8")
    js = (ROOT / "static/js/fitness.js").read_text(encoding="utf-8")
    css = (ROOT / "static/fitness.css").read_text(encoding="utf-8")
    return html, js, css


def test_food_replacement_uses_searchable_selection_and_shows_nutrition():
    html, js, api = _assets()[0], _assets()[1], (ROOT / "static/js/api.js").read_text(encoding="utf-8")
    assert "ingredients" in api
    assert "category" in api
    # The UI must expose a Chinese search/filter/selection flow rather than an
    # opaque numeric prompt. Nutrition fields are needed to explain the swap.
    assert any(token in js for token in ("食材搜索", "搜索食材", "替换食材"))
    assert any(token in js for token in ("calories_per_100g", "营养", "nutrition"))
    assert any(token in js for token in ("data-ingredient", "ingredient_id", "replacement_ingredient_id"))
    assert "window.prompt" not in js


def test_forms_have_validation_and_feedback_without_technical_secrets():
    html, js, css = _assets()
    assert '<meta name="viewport"' in html
    assert 'required' in js
    for marker in ("保存档案", "目标", "禁忌", "已保存"):
        assert marker in js or marker in html
    assert "friendlyError" in js
    assert "API_KEY" not in js and "api_key" not in js.lower()


def test_training_and_diet_closures_are_wired():
    _html, js, _css = _assets()
    for marker in ("startWorkoutSession", "logWorkoutSet", "finishWorkoutSession", "set_number", "fatigue_rpe"):
        assert marker in js
    for marker in ("createMealLog", "replaceMealIngredient", "meal_plan_id", "image_ref"):
        assert marker in js
    for marker in ("确认份量", "份量", "当天汇总", "今日打卡", "营养"):
        assert marker in js


def test_review_empty_state_and_mobile_layout_are_present():
    html, js, css = _assets()
    assert "周复盘" in html and "身体指标" in html
    for marker in ("还没有复盘数据", "训练完成率", "饮食达成率", "下周建议"):
        assert marker in js
    assert "@media (min-width:700px)" in css
    assert "fitness-empty" in css and "fitness-status.error" in css and "fitness-toast" in css

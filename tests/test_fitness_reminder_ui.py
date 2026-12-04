"""Static contracts for the in-app fitness reminder workspace."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_reminder_workspace_is_reachable_from_fitness_page():
    html = (ROOT / "static/fitness.html").read_text(encoding="utf-8")
    assert 'data-view="reminders"' in html
    assert "提醒" in html


def test_reminder_ui_has_settings_todos_and_status_actions():
    js = (ROOT / "static/js/fitness.js").read_text(encoding="utf-8")
    api = (ROOT / "static/js/api.js").read_text(encoding="utf-8")
    css = (ROOT / "static/fitness.css").read_text(encoding="utf-8")
    for endpoint in (
        "/api/fitness/reminders/settings",
        "/api/fitness/reminders/todos",
        "/api/fitness/reminders/",
    ):
        assert endpoint in api
    for marker in (
        "reminder-settings-form",
        "提醒频率",
        "静默开始",
        "静默结束",
        "data-reminder-action",
        "已完成",
        "已跳过",
        "manual",
        "mock",
    ):
        assert marker in js
    for marker in ("reminder-list", "reminder-switch", "reminder-error"):
        assert marker in css
    assert "window.prompt" not in js


def test_reminder_actions_keep_idempotency_and_friendly_empty_state():
    js = (ROOT / "static/js/fitness.js").read_text(encoding="utf-8")
    assert "idempotency" in js
    assert "暂无提醒或待办" in js
    assert "默认只在应用内生成提醒" in js

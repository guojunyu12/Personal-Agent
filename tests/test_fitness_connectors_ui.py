"""Static contracts for health-device and notification-channel workspace UI."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_connector_pages_are_reachable_from_fitness_workspace():
    html = (ROOT / "static/fitness.html").read_text(encoding="utf-8")
    assert 'data-view="devices"' in html
    assert 'data-view="channels"' in html
    assert "设备连接" in html
    assert "通知渠道" in html


def test_connector_api_contracts_and_statuses_are_visible():
    api = (ROOT / "static/js/api.js").read_text(encoding="utf-8")
    js = (ROOT / "static/js/fitness.js").read_text(encoding="utf-8")
    css = (ROOT / "static/fitness.css").read_text(encoding="utf-8")
    for endpoint in (
        "/api/fitness/health-data/status",
        "/api/fitness/health-data/connections",
        "/api/fitness/health-data/connections/${enc(connectionId)}/sync",
        "/api/fitness/notifications/channels",
        "/pause",
        "/resume",
        "/test",
    ):
        assert endpoint in api
    for marker in (
        "connected",
        "manual",
        "mock",
        "adapter_pending",
        "failed",
        "health-sync-form",
        "通知渠道",
        "测试发送",
        "真实发送已确认",
        "未发送外部消息",
        "retryHealthDataSync",
    ):
        assert marker in js
    for marker in (
        "connector-list",
        "connector-row",
        "status-connected",
        "status-manual",
        "status-mock",
        "status-adapter_pending",
        "status-failed",
    ):
        assert marker in css
    assert "window.prompt" not in js


def test_connector_actions_use_idempotency_and_safe_import_flow():
    js = (ROOT / "static/js/fitness.js").read_text(encoding="utf-8")
    assert "idempotency(\"health-sync\")" in js
    assert "idempotency(\"health-import\")" in js
    assert "idempotency(\"channel-test\")" in js
    assert "选择 CSV/JSON 文件" in js
    assert "只保存必要的结构化数据和来源引用" in js

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_admin_model_page_distinguishes_saved_connectivity_and_real_call():
    script = (ROOT / "static/admin/admin.js").read_text(encoding="utf-8")
    for marker in ("配置已保存", "供应商可连接", "真实调用成功", "供应商连接测试", "真实调用测试", "diagnostic_message"):
        assert marker in script
    assert "供应商可连接不等于真实调用成功" in script
    assert "API_KEY" not in script
    assert "DEEPSEEK_API_KEY" not in script


def test_admin_model_page_explains_probe_is_not_real_call():
    script = (ROOT / "static/admin/admin.js").read_text(encoding="utf-8")
    assert "不代表真实模型调用成功" in script
    assert "mock 回退" in script


def test_admin_model_page_uses_real_call_flag_for_success_state():
    """A provider reachability response must not be rendered as a live call."""
    script = (ROOT / "static/admin/admin.js").read_text(encoding="utf-8")
    # The connection probe only updates the provider column.  The call column
    # is driven by the explicit real-call field returned by /test-call.
    assert "provider:result.provider_reachable?" in script
    assert "call:result.real_call_success?" in script
    assert "call:result.real_call_succeeded?" in script
    assert "真实调用未成功：" in script

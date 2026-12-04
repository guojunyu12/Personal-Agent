from pathlib import Path

from app.main import _chat_llm_status


ROOT = Path(__file__).resolve().parents[1]


def test_chat_llm_status_is_safe_and_distinguishes_fallback(monkeypatch):
    monkeypatch.setattr(
        "app.gateway.llm_gateway.runtime_reliability",
        lambda: {
            "configuration_saved": True,
            "provider_reachable": False,
            "real_call_success": False,
            "mode": "mock_fallback",
            "last_error": "secret provider body",
        },
    )
    result = _chat_llm_status()
    assert result["mode"] == "mock_fallback"
    assert result["real_call_success"] is False
    assert "降级到 mock" in result["message"]
    assert "secret provider body" not in str(result)


def test_chat_ui_does_not_treat_llm_live_as_verified():
    app_js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    flows_js = (ROOT / "static/js/flows.js").read_text(encoding="utf-8")
    index_html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert "真实模型不可用，已降级 mock" in app_js
    assert "live_verified" in app_js
    assert '"llm-status"' in flows_js
    assert 'id="llmStatus"' in index_html

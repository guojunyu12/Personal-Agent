from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fitness_live_smoke", ROOT / "scripts/fitness_live_smoke.py")
assert SPEC and SPEC.loader
smoke_module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = smoke_module
SPEC.loader.exec_module(smoke_module)


class Response:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class Client:
    def __init__(self, *, llm: str = "mock", fallback: bool = False):
        self.llm = llm
        self.fallback = fallback

    def get(self, path):
        assert path == "/health"
        return Response(200, {"ok": True, "llm": self.llm})

    def post(self, path, json=None):
        if path == "/api/session":
            return Response(200, {"ok": True, "data": {"user_id": "smoke-user"}})
        assert path == "/api/chat"
        if self.fallback:
            return Response(200, {"ok": True, "data": {"fallback_reason": "connect"}})
        return Response(200, {"ok": True, "data": {"mode": "live", "ok": True}})


def test_smoke_distinguishes_live_configuration_from_mock_fallback(capsys):
    smoke = smoke_module.Smoke(Client(llm="live", fallback=True))
    smoke.run()
    assert smoke.model_mode == "live"
    assert smoke.print_summary() == 0
    output = capsys.readouterr().out
    assert "llm=live（配置状态），真实调用=mock" in output
    assert "你好，请用一句话" not in output
    assert "API_KEY" not in output


def test_smoke_reports_confirmed_live_steps(capsys):
    smoke = smoke_module.Smoke(Client(llm="live", fallback=False))
    smoke.run()
    assert smoke.print_summary(require_live=True) == 0
    output = capsys.readouterr().out
    assert "真实调用=live" in output
    assert "步骤通过数=7/7" in output


def test_smoke_mock_mode_is_acceptable_without_credentials(capsys):
    smoke = smoke_module.Smoke(Client(llm="mock", fallback=True))
    smoke.run()
    assert smoke.print_summary() == 0
    output = capsys.readouterr().out
    assert "llm=mock（配置状态），真实调用=mock" in output


class BrokenClient:
    def get(self, _path):
        raise TimeoutError("upstream timeout")


def test_smoke_sanitizes_timeout_failure(capsys):
    smoke = smoke_module.Smoke(BrokenClient())
    smoke.run()
    assert smoke.print_summary() == 1
    output = capsys.readouterr().out
    assert "请求超时" in output
    assert "upstream timeout" not in output


def test_smoke_failure_labels_are_chinese_and_bounded():
    assert smoke_module._failure(status=401) == "身份认证失败"
    assert smoke_module._failure(status=403) == "没有访问权限"
    assert smoke_module._failure(status=404) == "接口或模型不存在"
    assert smoke_module._failure(status=429) == "供应商限流"
    assert smoke_module._failure(status=503) == "服务返回错误"


@pytest.mark.parametrize(
    ("detail", "label"),
    [
        ("provider_error:dns getaddrinfo failed", "DNS 解析失败"),
        ("ReadTimeout upstream", "请求超时"),
        ("HTTP 401 unauthorized", "身份认证失败（401）"),
        ("model_not_found 404", "接口或模型不存在（404）"),
        ("no_api_key", "未配置 API Key"),
    ],
)
def test_runtime_failure_is_reduced_to_safe_category(detail, label):
    assert smoke_module._runtime_failure(detail) == label

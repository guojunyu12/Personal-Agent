from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fitness_embedding_smoke", ROOT / "scripts/fitness_embedding_smoke.py")
assert SPEC and SPEC.loader
module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)


def test_embedding_failure_reason_is_redacted():
    assert module._reason(RuntimeError("401 Authorization Bearer secret-value")) == "凭证无效（401）"
    assert module._reason(TimeoutError("upstream timeout")) == "请求超时"
    assert module._reason(RuntimeError("getaddrinfo failed")) == "DNS 解析失败"
    assert "secret-value" not in module._reason(RuntimeError("secret-value"))


def test_smoke_prints_only_metadata_and_accepts_mock(monkeypatch, capsys):
    monkeypatch.setattr(module, "_load_env", lambda: None)
    import app.gateway.embeddings as embeddings

    monkeypatch.setattr(embeddings, "embedding_config_status", lambda: {"provider": "火山云", "model": "doubao-embedding-vision", "configured": False})
    # ``main`` imports the module object from the gateway, so this test covers
    # the safe no-credential branch without making a network request.
    assert module.main([]) == 0
    output = capsys.readouterr().out
    payload = json.loads(output)
    assert payload["embedding"] == "mock"
    assert payload["provider"] == "火山云"
    assert "未配置凭证" in payload["reason"]
    assert "secret" not in output.lower()

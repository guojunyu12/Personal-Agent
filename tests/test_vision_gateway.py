"""Transient multimodal gateway calls used by the food-image workflow."""

from __future__ import annotations

import json

import httpx
from pydantic import BaseModel, Field

from app.gateway import config as gw_config
from app.gateway import core, limiter, providers, usage
from app.gateway import llm_gateway as gw


class VisionDraft(BaseModel):
    candidates: list[str] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)


def _ok(payload: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": payload}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 8}},
    )


def _configure(monkeypatch, handler, *, vision: bool = True):
    for key in list(__import__("os").environ):
        if key.startswith(gw_config._ENV_PREFIXES) or key == "VISION_TEST_KEY":
            monkeypatch.delenv(key, raising=False)
    doc = {
        "models": {"vision": {"base_url": "https://vision.example/v1", "model": "vision-model", "api_key_env": "VISION_TEST_KEY"}},
        "tiers": {"fast": [], "strong": []},
    }
    if vision:
        doc["tasks"] = {"vision": "vision"}
    monkeypatch.setenv("LLM_CONFIG_JSON", json.dumps(doc))
    if vision:
        monkeypatch.setenv("VISION_TEST_KEY", "test-key-only")
    providers.set_transport_factory(lambda: httpx.MockTransport(handler))
    gw_config.reset_config_cache()
    limiter.reset()
    usage.reset()


def _cleanup():
    providers.set_transport_factory(None)
    gw_config.reset_config_cache()
    limiter.reset()
    usage.reset()


def test_vision_json_sends_transient_multimodal_content(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return _ok('{"candidates":["鸡胸肉"],"confidence":0.91}')

    _configure(monkeypatch, handler)
    try:
        out = gw.vision_json("识别食物，只返回 JSON", "给出候选食材和置信度", image_url="data:image/png;base64,not-a-real-image", response_model=VisionDraft, fallback={"candidates": ["需手动确认"], "confidence": 0})
        assert out["candidates"] == ["鸡胸肉"]
        body = json.loads(requests[0].content)
        content = body["messages"][1]["content"]
        assert content[0] == {"type": "text", "text": "给出候选食材和置信度"}
        assert content[1]["type"] == "image_url"
        assert content[1]["image_url"]["url"].startswith("data:image/png;")
    finally:
        _cleanup()


def test_vision_without_selected_role_is_mock_and_makes_no_request(monkeypatch):
    requests = []
    _configure(monkeypatch, lambda request: requests.append(request) or _ok("{}"), vision=False)
    try:
        out = gw.vision_json("识别食物", "只返回 JSON", image_url="data:image/jpeg;base64,transient", fallback={"candidates": ["请手动录入"], "confidence": 0})
        assert out["candidates"] == ["请手动录入"]
        assert out["_mode"] == "mock"
        assert requests == []
    finally:
        _cleanup()


def test_vision_timeout_uses_safe_mock_fallback(monkeypatch):
    def handler(_request):
        raise httpx.ReadTimeout("upstream timeout")

    _configure(monkeypatch, handler)
    try:
        out = gw.vision_json("识别食物", "只返回 JSON", image_url="data:image/png;base64,transient", timeout=1, fallback={"candidates": ["请手动录入"], "confidence": 0})
        assert out["candidates"] == ["请手动录入"]
        assert out["_mode"] == "mock_fallback"
    finally:
        _cleanup()


def test_vision_invalid_structured_output_falls_back_without_private_image_in_trace(monkeypatch):
    def handler(_request):
        return _ok('{"private_image":"never-store-this"}')

    _configure(monkeypatch, handler)
    try:
        from app.agent.harness.context import step_context

        with step_context() as ctx:
            out = gw.vision_json("识别食物", "只返回 JSON", image_url="data:image/png;base64,private-image-bytes", response_model=VisionDraft, fallback={"candidates": ["请手动录入"], "confidence": 0})
        assert out["candidates"] == ["请手动录入"]
        assert out["_mode"] == "mock_fallback"
        trace = json.dumps(ctx, ensure_ascii=False)
        assert "private-image-bytes" not in trace
        assert "private_image" not in trace
    finally:
        _cleanup()

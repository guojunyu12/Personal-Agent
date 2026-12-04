#!/usr/bin/env python3
"""健身 Personal-Agent 模型调用 smoke。

默认使用 FastAPI TestClient，因此不需要绑定本地端口；传入 ``--base-url``
可检查已经启动的服务。脚本只输出状态、步骤计数和脱敏失败类别，不输出
模型响应、请求体、用户隐私或任何凭证。没有真实凭证时，mock 回退仍是可接受结果。

Examples:
    .venv/bin/python scripts/fitness_live_smoke.py
    .venv/bin/python scripts/fitness_live_smoke.py --base-url http://127.0.0.1:8787
    .venv/bin/python scripts/fitness_live_smoke.py --require-live
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load_local_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=False)
    except Exception:
        return


def _failure(status: int | None = None, error: BaseException | None = None) -> str:
    if error is not None:
        name = type(error).__name__.lower()
        if "timeout" in name:
            return "请求超时"
        if "connect" in name or "dns" in name or "tls" in name:
            return "供应商网络连接失败"
        return "客户端执行异常"
    return {
        401: "身份认证失败",
        403: "没有访问权限",
        408: "请求超时",
        429: "供应商限流",
        404: "接口或模型不存在",
    }.get(status or 0, "服务返回错误")


def _runtime_failure(value: Any) -> str:
    """Map gateway/provider diagnostics to a short Chinese category.

    The gateway already strips credentials and request bodies.  The smoke
    script applies a second, deliberately small vocabulary so a provider's
    host name, response text, or exception detail never appears in the
    terminal report.
    """
    text = str(value or "").lower()
    if any(token in text for token in ("timeout", "timed out", "超时")):
        return "请求超时"
    if any(token in text for token in ("dns", "getaddrinfo", "name resolution")):
        return "DNS 解析失败"
    if any(token in text for token in ("tls", "ssl", "certificate")):
        return "TLS/证书验证失败"
    if "401" in text or "unauthor" in text or "auth_401" in text:
        return "身份认证失败（401）"
    if "403" in text or "forbidden" in text or "auth_403" in text:
        return "没有访问权限（403）"
    if "429" in text or "rate" in text or "限流" in text:
        return "供应商限流（429）"
    if "404" in text or "not_found" in text or "model_not_found" in text:
        return "接口或模型不存在（404）"
    if any(token in text for token in ("5xx", "server", "502", "503", "504")):
        return "供应商服务错误（5xx）"
    if any(token in text for token in ("empty", "no_content", "空响应")):
        return "模型返回空响应"
    if any(token in text for token in ("no_key", "no_api_key", "credential")):
        return "未配置 API Key"
    return "真实模型调用失败"


def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _call_mode(payload: Any) -> str | None:
    """Read only explicit gateway metadata; never infer live from /health."""
    for item in _walk(payload):
        mode = str(item.get("mode") or item.get("llm_mode") or "").lower()
        if mode == "live" and item.get("ok") is True:
            return "live"
        if mode in {"mock", "mock_fallback", "fallback"} or item.get("fallback_reason"):
            return "mock"
    return None


@dataclass
class Step:
    name: str
    ok: bool
    reason: str = ""
    mode: str | None = None


class Smoke:
    def __init__(self, client: Any):
        self.client = client
        self.steps: list[Step] = []
        self.uid = ""
        self.model_mode = "mock"
        self.call_modes: list[str] = []
        self.failure_reasons: list[str] = []

    def add(self, name: str, response: Any = None, *, error: BaseException | None = None,
            ok: bool | None = None) -> Any:
        if error is not None:
            step_ok = False
            reason = _failure(error=error)
            payload = None
        else:
            status = getattr(response, "status_code", None)
            try:
                payload = response.json()
            except Exception:
                payload = {}
            step_ok = bool(status is not None and 200 <= status < 300) if ok is None else bool(ok)
            reason = "" if step_ok else _failure(status=status)
            mode = _call_mode(payload)
            if mode:
                self.call_modes.append(mode)
            for item in _walk(payload):
                fallback_reason = item.get("fallback_reason")
                if fallback_reason:
                    self.failure_reasons.append(_runtime_failure(fallback_reason))
        self.steps.append(Step(name, step_ok, reason, _call_mode(payload) if error is None else None))
        return payload

    def run(self) -> None:
        try:
            health_response = self.client.get("/health")
            health = self.add("健康检查", health_response)
            self.model_mode = str((health or {}).get("llm") or "mock")
        except Exception as exc:  # pragma: no cover - transport-specific
            self.add("健康检查", error=exc)
            return

        try:
            session = self.client.post("/api/session")
            payload = self.add("签发用户会话", session)
            self.uid = str((payload or {}).get("data", {}).get("user_id") or "")
        except Exception as exc:
            self.add("签发用户会话", error=exc)
            return
        if not self.uid:
            self.steps.append(Step("用户身份注入", False, "没有拿到用户会话"))
            return

        prompts = (
            ("普通聊天", "你好，请用一句话说明你能怎样帮助我"),
            ("读取健身档案", "读取我的健身档案"),
            ("生成训练计划", "帮我生成一周训练计划"),
            ("生成今日食谱", "帮我生成今天的单日食谱"),
            ("生成周复盘", "帮我做最近一周健身复盘"),
        )
        for name, prompt in prompts:
            try:
                response = self.client.post("/api/chat", json={"user_id": self.uid, "message": prompt})
                payload = self.add(name, response)
                # The health endpoint reports the last gateway call separately
                # from the static ``llm=live`` configuration flag. Use it only
                # when the server explicitly exposes a verified result.
                try:
                    latest = self.client.get("/health").json()
                    reliability = ((latest.get("gateway") or {}).get("reliability") or {})
                    if reliability.get("real_call_success") is True:
                        self.call_modes.append("live")
                    elif reliability.get("real_call_success") is False and reliability.get("last_error"):
                        self.call_modes.append("mock")
                        self.failure_reasons.append(_runtime_failure(reliability.get("last_error")))
                except Exception:
                    pass
            except Exception as exc:
                self.add(name, error=exc)

    @property
    def passed(self) -> int:
        return sum(item.ok for item in self.steps)

    def print_summary(self, *, require_live: bool = False) -> int:
        configured = "live" if self.model_mode == "live" else "mock"
        actual = "live" if self.call_modes and all(m == "live" for m in self.call_modes) else "mock"
        if not self.call_modes and configured == "live":
            actual = "未确认（可能已回退 mock）"
        print(f"llm={configured}（配置状态），真实调用={actual}")
        print(f"步骤通过数={self.passed}/{len(self.steps)}")
        for item in self.steps:
            suffix = f"：{item.reason}" if not item.ok else ""
            print(f"{'[PASS]' if item.ok else '[FAIL]'} {item.name}{suffix}")
        if self.failure_reasons:
            reasons = "；".join(dict.fromkeys(self.failure_reasons))
            print(f"失败原因：{reasons}")
        elif actual != "live":
            # A no-key mock run is valid for local development, but it must
            # still be explicit about why a real call was not confirmed.
            reason = "未配置 API Key，使用 mock" if configured == "mock" else "真实模型未返回成功响应"
            print(f"失败原因：{reason}")
        if require_live and actual != "live":
            print("[FAIL] 真实调用验收：没有确认到真实模型成功响应")
            return 1
        return 0 if self.steps and self.passed == len(self.steps) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="", help="已启动服务地址；默认使用 TestClient")
    parser.add_argument("--require-live", action="store_true", help="要求每个模型步骤都确认真实响应")
    args = parser.parse_args()
    _load_local_env()
    # The smoke report is intentionally a compact status summary. Suppress
    # gateway request logs here; they may contain prompts or vendor metadata.
    logging.disable(logging.CRITICAL)

    if args.base_url:
        import httpx

        with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=120, trust_env=False) as client:
            smoke = Smoke(client)
            smoke.run()
            return smoke.print_summary(require_live=args.require_live)

    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        smoke = Smoke(client)
        smoke.run()
        return smoke.print_summary(require_live=args.require_live)


if __name__ == "__main__":
    raise SystemExit(main())

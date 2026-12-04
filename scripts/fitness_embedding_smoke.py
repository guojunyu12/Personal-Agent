#!/usr/bin/env python3
"""Run a redacted live/mock Embedding smoke test.

The script reads the operator-selected ``embedding`` role. It prints only
provider/model metadata, mode, vector dimensions and a bounded error class;
credentials, request text and provider response bodies are never printed.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=False)
    except Exception:
        return


def _reason(error: BaseException) -> str:
    text = f"{getattr(error, 'code', '')} {error}".lower()
    if "no_key" in text or "credential" in text or "api key" in text:
        return "未配置凭证"
    if "timeout" in text or "timed out" in text:
        return "请求超时"
    if "dns" in text or "getaddrinfo" in text or "name resolution" in text:
        return "DNS 解析失败"
    if "tls" in text or "ssl" in text or "certificate" in text:
        return "TLS/证书连接失败"
    if "401" in text or "auth_401" in text or "unauthor" in text:
        return "凭证无效（401）"
    if "403" in text or "auth_403" in text or "forbidden" in text:
        return "没有访问权限（403）"
    if "429" in text or "rate" in text:
        return "供应商限流（429）"
    if "404" in text or "model_not_found" in text:
        return "模型或接口不存在（404）"
    if "5xx" in text or "server" in text:
        return "供应商服务错误（5xx）"
    if "empty" in text or "response" in text:
        return "返回为空或格式无效"
    return "Embedding 调用失败"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-live", action="store_true", help="没有真实向量时返回失败码")
    args = parser.parse_args(argv)
    _load_env()
    previous_disable = logging.root.manager.disable
    logging.disable(logging.CRITICAL)

    try:
        # Importing app.main applies the same local .env loading and operator DB
        # overlay used by the running FastAPI service.
        from app.main import app  # noqa: F401
        from app.gateway.embeddings import embed_knowledge_text, embedding_config_status

        status = embedding_config_status()
        metadata = {
            "provider": status.get("provider", ""),
            "model": status.get("model", ""),
            "configured": bool(status.get("configured")),
        }
        if not metadata["configured"]:
            print(json.dumps({"embedding": "mock", **metadata, "reason": "未配置凭证，使用 mock"}, ensure_ascii=False))
            return 1 if args.require_live else 0
        try:
            vector = embed_knowledge_text("健身训练动作规范与安全提示")
        except Exception as error:  # provider errors are intentionally redacted
            print(json.dumps({"embedding": "mock", **metadata, "reason": _reason(error)}, ensure_ascii=False))
            return 1 if args.require_live else 0
        print(json.dumps({"embedding": "live", **metadata, "embedding_model": vector.model, "dimensions": len(vector.vector)}, ensure_ascii=False))
        return 0
    finally:
        # A test suite may call ``main`` in-process; do not leave the global
        # logging manager disabled for unrelated tests or the host process.
        logging.disable(previous_disable)


if __name__ == "__main__":
    raise SystemExit(main())

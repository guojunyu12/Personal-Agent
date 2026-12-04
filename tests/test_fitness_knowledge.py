"""Knowledge import, privacy, versioning and fallback retrieval contracts."""
from __future__ import annotations

from uuid import uuid4

from app.fitness import knowledge_service as service
from app.fitness.knowledge_schemas import KnowledgeDocumentCreate
from app.gateway.embeddings import Embedding


def _uid(prefix: str = "kb") -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


def _doc(content: str, *, visibility: str = "private", source: str = "训练规范.md", key: str = "k1"):
    return KnowledgeDocumentCreate(title="训练规范", source_name=source, knowledge_base="fitness", source_type="markdown", content=content, visibility=visibility, idempotency_key=key)


def test_stable_split_and_dedup():
    text = "# 热身\n\n训练前进行动态热身。\n\n训练前进行动态热身。\n\n# 恢复\n\n训练后放松。"
    chunks_a = service.split_content(text)
    assert chunks_a == service.split_content(text)
    assert len(chunks_a) == 1
    assert chunks_a[0].count("训练前进行动态热身") == 1


def test_import_search_version_and_idempotent(uid):
    first, created = service.import_document(uid, _doc("俯卧撑保持躯干稳定，疼痛时停止。"))
    assert created and first["version"] == 1 and first["content_hash"]
    replay, replayed = service.import_document(uid, _doc("俯卧撑保持躯干稳定，疼痛时停止。"))
    assert not replayed and replay["id"] == first["id"]
    second, created = service.import_document(uid, _doc("俯卧撑保持躯干稳定，疼痛时停止。\n\n逐步增加次数。", key="k2"))
    assert created and second["version"] == 2
    result = service.search(uid, "俯卧撑", mode="keyword")
    assert result["results"] and any(item["source"]["version"] == 2 for item in result["results"])
    assert result["results"][0]["chunk_id"]


def test_public_and_private_rows_are_user_scoped(uid):
    other = _uid("other")
    service.import_document(uid, _doc("我的私有训练笔记：膝盖不适时停止。", key="private"))
    service.import_document(uid, _doc("公共动作规范：保持脊柱中立。", visibility="public", source="公共规范.md", key="public"))
    own = service.search(uid, "膝盖", mode="keyword")["results"]
    assert own and "私有训练" in own[0]["snippet"]
    assert not service.search(other, "膝盖", mode="keyword")["results"]
    public = service.search(other, "脊柱", mode="keyword")["results"]
    assert public and public[0]["source"]["visibility"] == "public"


def test_embedding_failure_falls_back_to_mock(monkeypatch, uid):
    def fail(*_args, **_kwargs):
        raise TimeoutError("timeout")
    monkeypatch.setattr(service.embeddings, "embed_knowledge_text", fail)
    row, _ = service.import_document(uid, _doc("饮食中保证蛋白质和蔬菜。", key="mock"))
    assert row["index_status"] == "indexed_mock"
    result = service.search(uid, "蛋白质", mode="hybrid")
    assert result["embedding_mode"] == "mock" and result["results"]


def test_semantic_embedding_retrieval_and_status(monkeypatch, uid):
    def embed(text, **_kwargs):
        return Embedding(vector=[1.0, 0.0] if "力量" in text else [0.0, 1.0], model="test-embedding")

    monkeypatch.setattr(service.embeddings, "embed_knowledge_text", embed)
    row, _ = service.import_document(uid, _doc("力量训练动作需要保持稳定。", source="live.md", key="live"))
    assert row["index_status"] == "indexed"
    found = service.search(uid, "力量训练", mode="semantic", threshold=0.9)
    assert found["embedding_mode"] == "live"
    assert found["results"] and found["results"][0]["embedding_status"] == "live"
    status = service.index_status(uid)
    assert status["embedding"] in {"live", "mixed"}
    assert "api_key" not in status.get("embedding_config", {})


def test_json_document_normalization_and_invalid_json(uid):
    payload = KnowledgeDocumentCreate(
        title="饮食原则 JSON",
        source_name="nutrition.json",
        source_type="json",
        content='{"protein": "每餐优先安排蛋白质", "order": 1}',
        idempotency_key="json-1",
    )
    row, created = service.import_document(uid, payload)
    assert created and row["source_type"] == "json" and row["chunk_count"] == 1
    invalid = payload.model_copy(update={"content": "{bad", "idempotency_key": "json-2"})
    try:
        service.import_document(uid, invalid)
    except ValueError as exc:
        assert "JSON" in str(exc)
    else:
        raise AssertionError("invalid JSON should be rejected")


def test_embedding_provider_path_and_citation(monkeypatch, uid):
    from app.gateway.embeddings import Embedding
    monkeypatch.setattr(service.embeddings, "embed_knowledge_text", lambda text, **_k: Embedding([1.0, 0.0], "operator-embedding"))
    row, _ = service.import_document(uid, _doc("安全提示：疼痛时停止训练。", source="安全提示.md", key="live"))
    assert row["index_status"] == "indexed"
    result = service.search(uid, "疼痛", mode="semantic")
    assert result["embedding_mode"] == "live"
    assert result["results"][0]["citation"].startswith("训练规范 · 安全提示.md")


def test_http_import_search_and_cross_user_isolation(client, auth):
    owner = _uid("http-owner")
    other = _uid("http-other")
    body = {"title": "饮食原则", "source_name": "饮食.md", "knowledge_base": "nutrition", "source_type": "markdown", "content": "蛋白质来源包括鸡胸肉和豆腐。", "visibility": "private", "idempotency_key": "http-1"}
    created = client.post("/api/fitness/knowledge/documents", json=body, headers=auth(owner))
    assert created.status_code in (200, 201), created.text
    found = client.get("/api/fitness/knowledge/search", params={"q": "蛋白质", "knowledge_base": "nutrition", "mode": "keyword"}, headers=auth(owner))
    assert found.status_code == 200 and found.json()["data"]["results"]
    hidden = client.get("/api/fitness/knowledge/search", params={"q": "蛋白质", "knowledge_base": "nutrition", "mode": "keyword"}, headers=auth(other))
    assert hidden.status_code == 200 and hidden.json()["data"]["results"] == []

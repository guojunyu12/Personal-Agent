"""Import, index and retrieve fitness/nutrition knowledge safely."""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from sqlalchemy import func, select

from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal
from app.gateway import embeddings

from .knowledge_models import FitnessKnowledgeChunk, FitnessKnowledgeDocument, now

MAX_CHUNK_CHARS = 800
CHUNK_OVERLAP = 80
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-z0-9_]+")


def _uid(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        raise ValueError("user_id required")
    return value


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalise_content(content: str, source_type: str) -> str:
    if source_type == "json":
        try:
            value = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError("JSON 知识文档格式无效") from exc
        return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)
    lines = [line.rstrip() for line in content.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: list[str] = []
    blank = False
    for line in lines:
        if not line.strip():
            if not blank:
                out.append("")
            blank = True
        else:
            out.append(line.strip())
            blank = False
    return "\n".join(out).strip()


def split_content(content: str, *, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Stable paragraph/heading splitter with bounded overlap."""
    text = _normalise_content(content, "markdown")
    if not text:
        return []
    paragraphs = [part.strip() for part in re.split(r"\n{2,}", text) if part.strip()]
    unique_paragraphs: list[str] = []
    seen_paragraphs: set[str] = set()
    for paragraph in paragraphs:
        digest = _hash(paragraph)
        if digest not in seen_paragraphs:
            seen_paragraphs.add(digest)
            unique_paragraphs.append(paragraph)
    paragraphs = unique_paragraphs
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        for piece in [paragraph[i : i + max_chars] for i in range(0, len(paragraph), max_chars)] or [paragraph]:
            candidate = f"{current}\n\n{piece}" if current else piece
            if current and len(candidate) > max_chars:
                chunks.append(current)
                overlap = current[-CHUNK_OVERLAP:]
                current = f"{overlap}\n\n{piece}" if overlap else piece
                while len(current) > max_chars:
                    chunks.append(current[:max_chars])
                    current = current[max_chars:]
            else:
                current = candidate
    if current:
        chunks.append(current)
    seen: set[str] = set()
    result: list[str] = []
    for chunk in chunks:
        chunk = chunk.strip()
        digest = _hash(chunk)
        if chunk and digest not in seen:
            seen.add(digest)
            result.append(chunk)
    return result


def _mock_vector(text: str, dimensions: int = 64) -> list[float]:
    raw = hashlib.sha256(text.encode("utf-8")).digest()
    values = [((raw[i % len(raw)] / 255.0) * 2.0) - 1.0 for i in range(dimensions)]
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [round(value / norm, 8) for value in values]


def _vector(raw: str) -> list[float] | None:
    try:
        value = json.loads(raw or "")
        if not isinstance(value, list) or not value:
            return None
        values = [float(item) for item in value]
        return values if all(math.isfinite(item) for item in values) else None
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _cosine(left: list[float] | None, right: list[float] | None) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    nl = math.sqrt(sum(a * a for a in left))
    nr = math.sqrt(sum(b * b for b in right))
    return max(0.0, min(1.0, dot / (nl * nr))) if nl and nr else 0.0


def _tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for item in _TOKEN_RE.findall(text.lower()):
        tokens.add(item)
        if len(item) > 1 and not item.isascii():
            tokens.update(item[i : i + 2] for i in range(len(item) - 1))
    return tokens


def _keyword_score(query: str, text: str) -> float:
    q = _tokens(query)
    if not q:
        return 0.0
    overlap = len(q & _tokens(text)) / len(q)
    return round(min(1.0, max(overlap, 0.85 if query.strip().lower() in text.lower() else 0.0)), 6)


def _embed(text: str) -> tuple[list[float], str, str]:
    try:
        method = getattr(embeddings, "embed_knowledge_text", None)
        result = method(text) if method else embeddings._embed_text(text)
        if result is not None and getattr(result, "vector", None):
            return [float(item) for item in result.vector], str(result.model), "live"
    except Exception:
        pass
    return _mock_vector(text), "mock-hash", "mock"


def _warm_embedding_config() -> None:
    """Resolve the operator embedding role before opening a write transaction.

    The operator config is stored in SQLite. Resolving it while a knowledge
    document write transaction is already open can hit SQLite's writer lock;
    the gateway then safely falls back to its default mock provider. Warming
    the cached, metadata-only gateway config first keeps real Embedding calls
    available without weakening transaction or ownership checks.
    """
    try:
        embeddings.embedding_config_status()
    except Exception:
        return


def _doc_dict(row: FitnessKnowledgeDocument) -> dict[str, Any]:
    return {"id": row.id, "title": row.title, "source_name": row.source_name, "source_uri": row.source_uri, "knowledge_base": row.knowledge_base, "source_type": row.source_type, "content_hash": row.content_hash, "version": row.version, "visibility": "public" if row.user_id is None else "private", "updated_at_source": row.updated_at_source.isoformat() if row.updated_at_source else None, "index_status": row.index_status, "index_attempts": row.index_attempts, "last_error": row.last_error or None, "chunk_count": row.chunk_count, "created_at": row.created_at.isoformat() if row.created_at else None, "updated_at": row.updated_at.isoformat() if row.updated_at else None}


def _audit(uid: str, action: str, entity_id: int | None = None) -> None:
    try:
        from app.agent.harness.traces import record_step
        record_step(thread_id=f"fitness-knowledge:{action}", user_id=uid, intent="fitness_knowledge", tool=action, params={"entity_id": str(entity_id or "")}, result_summary="knowledge operation completed")
    except Exception:
        return


def _index_document(session, row: FitnessKnowledgeDocument, chunks: list[str]) -> dict[str, Any]:
    row.index_attempts = int(row.index_attempts or 0) + 1
    row.last_error = ""
    session.query(FitnessKnowledgeChunk).filter(FitnessKnowledgeChunk.document_id == row.id).delete(synchronize_session=False)
    statuses: list[str] = []
    for index, text in enumerate(chunks):
        vector, model, status = _embed(text)
        statuses.append(status)
        session.add(FitnessKnowledgeChunk(document_id=row.id, user_id=row.user_id, chunk_index=index, chunk_hash=_hash(text), text=text, version=row.version, embedding_json=json.dumps(vector, ensure_ascii=False), embedding_model=model, embedding_status=status, embedding_attempts=1, last_error=""))
    row.chunk_count = len(chunks)
    row.index_status = "indexed" if statuses and all(item == "live" for item in statuses) else "indexed_mock" if statuses else "failed"
    if not statuses:
        row.last_error = "empty_content"
    row.updated_at = now()
    return {"status": row.index_status, "chunks": len(chunks), "embedding_mode": "live" if statuses and all(item == "live" for item in statuses) else "mock"}


def _allow_public_index_write(session, row: FitnessKnowledgeDocument) -> None:
    """Allow this transaction to finish indexing a public row after flush.

    Public rows have ``user_id=NULL`` and are visible to every account. The
    scoped session normally rejects updates to ownerless private-table rows;
    indexing is the one controlled write path that needs to mutate status and
    chunks after flushing the document id.
    """
    if row.user_id is None and row.id is not None:
        writes = session.info.setdefault("fitness_knowledge_public_writes", set())
        writes.add(row.id)


def import_document(uid: str, payload) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    normalized = _normalise_content(payload.content, payload.source_type)
    if not normalized:
        raise ValueError("知识文档内容不能为空")
    content_hash = _hash(normalized)
    owner = None if payload.visibility == "public" else uid
    chunks = split_content(normalized)
    _warm_embedding_config()
    with SessionLocal() as session, session.begin():
        owner_pred = FitnessKnowledgeDocument.user_id.is_(None) if owner is None else FitnessKnowledgeDocument.user_id == owner
        replay = session.scalar(select(FitnessKnowledgeDocument).where(owner_pred, FitnessKnowledgeDocument.idempotency_key == payload.idempotency_key))
        if replay:
            return _doc_dict(replay), False
        existing = session.scalar(select(FitnessKnowledgeDocument).where(owner_pred, FitnessKnowledgeDocument.knowledge_base == payload.knowledge_base, FitnessKnowledgeDocument.content_hash == content_hash))
        if existing:
            return _doc_dict(existing), False
        max_version = session.scalar(select(func.max(FitnessKnowledgeDocument.version)).where(owner_pred, FitnessKnowledgeDocument.knowledge_base == payload.knowledge_base, FitnessKnowledgeDocument.source_name == payload.source_name)) or 0
        row = FitnessKnowledgeDocument(user_id=owner, knowledge_base=payload.knowledge_base, title=payload.title, source_name=payload.source_name, source_uri=payload.source_uri, source_type=payload.source_type, content_hash=content_hash, idempotency_key=payload.idempotency_key, version=int(max_version) + 1, updated_at_source=payload.updated_at_source, index_status="pending", index_attempts=0)
        session.add(row)
        session.flush()
        _allow_public_index_write(session, row)
        _index_document(session, row, chunks)
        result = _doc_dict(row)
        doc_id = row.id
    _audit(uid, "knowledge.document.import", doc_id)
    return result, True


def list_documents(uid: str, knowledge_base: str | None = None) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        query = select(FitnessKnowledgeDocument).where((FitnessKnowledgeDocument.user_id.is_(None)) | (FitnessKnowledgeDocument.user_id == uid)).order_by(FitnessKnowledgeDocument.updated_at.desc(), FitnessKnowledgeDocument.id.desc())
        if knowledge_base:
            query = query.where(FitnessKnowledgeDocument.knowledge_base == knowledge_base)
        return [_doc_dict(row) for row in session.scalars(query).all()]


def _owned_doc(session, uid: str, document_id: int) -> FitnessKnowledgeDocument:
    row = session.scalar(select(FitnessKnowledgeDocument).where(FitnessKnowledgeDocument.id == document_id, (FitnessKnowledgeDocument.user_id.is_(None)) | (FitnessKnowledgeDocument.user_id == uid)))
    if row is None:
        raise NotFound()
    return row


def rebuild_document(uid: str, document_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    _warm_embedding_config()
    with SessionLocal() as session, session.begin():
        row = _owned_doc(session, uid, document_id)
        chunks = [chunk.text for chunk in session.scalars(select(FitnessKnowledgeChunk).where(FitnessKnowledgeChunk.document_id == row.id).order_by(FitnessKnowledgeChunk.chunk_index)).all()]
        _allow_public_index_write(session, row)
        result = _index_document(session, row, chunks)
        result["document"] = _doc_dict(row)
    _audit(uid, "knowledge.document.rebuild", document_id)
    return result


def search(uid: str, query: str, *, knowledge_base: str | None = None, mode: str = "hybrid", top_k: int = 5, threshold: float = 0.0) -> dict[str, Any]:
    uid = _uid(uid)
    query = str(query or "").strip()
    if not query:
        raise ValueError("q 不能为空")
    top_k = max(1, min(int(top_k), 50))
    threshold = max(0.0, min(float(threshold), 1.0))
    db.init_db()
    query_vec: list[float] | None = None
    embedding_mode = "mock"
    if mode in {"semantic", "hybrid"}:
        query_vec, _model, embedding_mode = _embed(query)
    with SessionLocal() as session:
        statement = select(FitnessKnowledgeChunk, FitnessKnowledgeDocument).join(FitnessKnowledgeDocument, FitnessKnowledgeDocument.id == FitnessKnowledgeChunk.document_id).where((FitnessKnowledgeDocument.user_id.is_(None)) | (FitnessKnowledgeDocument.user_id == uid), (FitnessKnowledgeChunk.user_id.is_(None)) | (FitnessKnowledgeChunk.user_id == uid))
        if knowledge_base:
            statement = statement.where(FitnessKnowledgeDocument.knowledge_base == knowledge_base)
        rows = session.execute(statement).all()
        output: list[dict[str, Any]] = []
        for chunk, document in rows:
            keyword = _keyword_score(query, chunk.text)
            semantic = _cosine(query_vec, _vector(chunk.embedding_json)) if query_vec else 0.0
            # A deterministic local vector is useful for indexing continuity,
            # but it is not semantic evidence. When live embedding is absent,
            # semantic mode falls back to transparent keyword scoring.
            score = keyword if mode == "keyword" or (mode == "semantic" and embedding_mode == "mock") else semantic if mode == "semantic" else round(max(keyword, semantic * 0.85 + keyword * 0.15), 6)
            if score <= 0 or score < threshold:
                continue
            source = {"document_id": document.id, "title": document.title, "source_name": document.source_name, "updated_at": (document.updated_at_source or document.updated_at).isoformat() if (document.updated_at_source or document.updated_at) else None, "version": document.version, "knowledge_base": document.knowledge_base, "visibility": "public" if document.user_id is None else "private"}
            output.append({"chunk_id": chunk.id, "relevance": round(score, 6), "snippet": chunk.text[:800], "citation": f"{document.title} · {document.source_name} · v{document.version} · 片段 {chunk.chunk_index + 1}", "source": source, "embedding_status": chunk.embedding_status})
    output.sort(key=lambda item: (-item["relevance"], item["chunk_id"]))
    return {"query": query, "mode": mode, "embedding_mode": embedding_mode, "results": output[:top_k], "disclaimer": "知识库内容仅供参考，请结合个人情况并在需要时咨询专业人士。"}


def citations_for(uid: str, queries: str | list[str], *, knowledge_base: str | None = "fitness", top_k: int = 5) -> list[dict[str, Any]]:
    """Best-effort structured citations for generated fitness responses."""
    query_list = [queries] if isinstance(queries, str) else list(queries or [])
    seen: set[int] = set()
    results: list[dict[str, Any]] = []
    for query in query_list:
        try:
            found = search(uid, str(query), knowledge_base=knowledge_base, mode="keyword", top_k=top_k, threshold=0.0)
        except Exception:
            continue
        for item in found.get("results", []):
            chunk_id = int(item.get("chunk_id") or 0)
            if chunk_id and chunk_id in seen:
                continue
            if chunk_id:
                seen.add(chunk_id)
            results.append(item)
            if len(results) >= top_k:
                return results
    return results


def index_status(uid: str) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        docs = session.scalars(select(FitnessKnowledgeDocument).where((FitnessKnowledgeDocument.user_id.is_(None)) | (FitnessKnowledgeDocument.user_id == uid))).all()
        statuses: dict[str, int] = {}
        for row in docs:
            statuses[row.index_status] = statuses.get(row.index_status, 0) + 1
        indexed = [row.index_status == "indexed" for row in docs]
        embedding_state = "live" if indexed and all(indexed) else "mock" if not any(indexed) else "mixed"
        return {
            "documents": len(docs),
            "by_status": statuses,
            "embedding": embedding_state,
            "embedding_config": embeddings.embedding_config_status(),
            "failed": [row.id for row in docs if row.index_status == "failed"],
        }

"""Authenticated knowledge import and retrieval APIs."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError

from app.auth import require_user
from app.data_access import NotFound, user_scope
from app.models import ApiResponse

from . import knowledge_service as service
from .knowledge_schemas import KnowledgeDocumentCreate

router = APIRouter(prefix="/api/fitness/knowledge", tags=["fitness-knowledge"])


def _run(uid: str, fn, *args, **kwargs):
    with user_scope(uid):
        return fn(*args, **kwargs)


def _not_found() -> HTTPException:
    return HTTPException(404, detail={"code": "not_found", "message": "没有找到这条知识文档"})


@router.post("/documents", status_code=201)
def import_document(body: KnowledgeDocumentCreate, uid: str = Depends(require_user)):
    try:
        result, created = _run(uid, service.import_document, uid, body)
    except (ValueError, IntegrityError) as exc:
        raise HTTPException(422 if isinstance(exc, ValueError) else 409, detail=str(exc)) from exc
    return ApiResponse(status="fitness_knowledge_document", data={"document": result, "idempotent_replay": not created})


@router.get("/documents")
def documents(knowledge_base: str | None = Query(default=None, max_length=64), uid: str = Depends(require_user)):
    return ApiResponse(status="fitness_knowledge_documents", data={"documents": _run(uid, service.list_documents, uid, knowledge_base)})


@router.post("/documents/{document_id}/rebuild")
def rebuild(document_id: int, uid: str = Depends(require_user)):
    try:
        result = _run(uid, service.rebuild_document, uid, document_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="fitness_knowledge_rebuild", data=result)


@router.get("/index-status")
def status(uid: str = Depends(require_user)):
    return ApiResponse(status="fitness_knowledge_index_status", data={"index": _run(uid, service.index_status, uid)})


@router.get("/search")
def search(
    q: str = Query(..., min_length=1, max_length=1000),
    knowledge_base: str | None = Query(default=None, max_length=64),
    mode: str = Query(default="hybrid", pattern="^(keyword|semantic|hybrid)$"),
    top_k: int = Query(default=5, ge=1, le=50),
    threshold: float = Query(default=0.0, ge=0.0, le=1.0),
    uid: str = Depends(require_user),
):
    try:
        result = _run(uid, service.search, uid, q, knowledge_base=knowledge_base, mode=mode, top_k=top_k, threshold=threshold)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return ApiResponse(status="fitness_knowledge_search", data=result)

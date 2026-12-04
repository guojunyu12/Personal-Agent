"""Operator-only control plane for the public fitness knowledge base.

The user-facing knowledge endpoints intentionally expose only the current
user's public/private rows.  This router is the operations surface for
public, curated documents: it accepts Markdown/JSON content, rebuilds the
index, and reports status without returning document bodies or credentials.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.agent.harness.admin import AdminPrincipal, AuditedAdminRoute, require_scope
from app.data_access import NotFound, system_scope

from app.fitness import knowledge_service as service
from app.fitness.knowledge_schemas import KnowledgeDocumentCreate

router = APIRouter(
    prefix="/api/admin/fitness-knowledge",
    tags=["admin-fitness-knowledge"],
    route_class=AuditedAdminRoute,
)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "not_found", "message": "没有找到这条公共知识文档"})


@router.get("/documents", dependencies=[Depends(require_scope("models:read"))])
def documents(
    knowledge_base: str | None = Query(default=None, max_length=64),
    principal: AdminPrincipal = Depends(require_scope("models:read")),
):
    # A system scope lets the service see all public rows while its explicit
    # public predicate keeps private user notes out of this operations view.
    with system_scope():
        rows = service.list_documents(principal.name, knowledge_base)
    return {"ok": True, "status": "fitness_knowledge_documents", "data": {"documents": rows}}


@router.get("/index-status", dependencies=[Depends(require_scope("models:read"))])
def index_status(principal: AdminPrincipal = Depends(require_scope("models:read"))):
    with system_scope():
        status = service.index_status(principal.name)
    return {"ok": True, "status": "fitness_knowledge_index_status", "data": {"index": status}}


@router.post("/documents", status_code=201, dependencies=[Depends(require_scope("models:write"))])
def import_document(
    body: KnowledgeDocumentCreate,
    principal: AdminPrincipal = Depends(require_scope("models:write")),
):
    if body.visibility != "public":
        raise HTTPException(status_code=422, detail={"code": "public_only", "message": "运营后台只能导入公共知识文档"})
    try:
        with system_scope():
            result, created = service.import_document(principal.name, body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "ok": True,
        "status": "fitness_knowledge_document",
        "data": {"document": result, "idempotent_replay": not created},
    }


@router.post("/documents/{document_id}/rebuild", dependencies=[Depends(require_scope("models:write"))])
def rebuild_document(
    document_id: int,
    principal: AdminPrincipal = Depends(require_scope("models:write")),
):
    try:
        with system_scope():
            result = service.rebuild_document(principal.name, document_id)
    except NotFound as exc:
        raise _not_found() from exc
    return {"ok": True, "status": "fitness_knowledge_rebuild", "data": result}

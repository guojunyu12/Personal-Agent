"""Authenticated P0-1 fitness profile, goal, and constraint endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, status

from app.auth import require_user
from app.data_access import NotFound, user_scope
from app.models import ApiResponse

from . import service
from .schemas import (
    ConfirmRequest,
    FitnessGoalCreate,
    FitnessGoalPatch,
    FitnessProfilePatch,
    HealthConstraintCreate,
    HealthConstraintPatch,
)

router = APIRouter(prefix="/api/fitness", tags=["fitness"])


def _not_found(exc: NotFound) -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "not_found", "message": "没有找到这条健身记录"})


def _run_scoped(uid: str, fn, *args, **kwargs):
    """Keep direct ASGI/router calls safe even outside SessionIdentityMiddleware."""
    with user_scope(uid):
        return fn(*args, **kwargs)


@router.get("/profile")
def profile(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_profile", data=_run_scoped(uid, service.get_profile, uid))


@router.patch("/profile")
def update_profile(body: FitnessProfilePatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.update_profile, uid, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_profile", data=result)


@router.post("/profile/forget")
def forget_profile(body: ConfirmRequest, uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认遗忘健身档案"})
    return ApiResponse(status="fitness_profile_forgotten", data=_run_scoped(uid, service.forget_profile, uid))


@router.delete("/profile")
def delete_profile(body: ConfirmRequest = Body(default=ConfirmRequest()), uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认删除健身档案"})
    return ApiResponse(status="fitness_profile_deleted", data=_run_scoped(uid, service.forget_profile, uid))


@router.get("/goals")
def goals(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="fitness_goals", data={"goals": _run_scoped(uid, service.list_goals, uid)})


@router.post("/goals", status_code=status.HTTP_201_CREATED)
def create_goal(body: FitnessGoalCreate, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.create_goal, uid, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_goal", data={"goal": result})


@router.patch("/goals/{goal_id}")
def update_goal(goal_id: int, body: FitnessGoalPatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.update_goal, uid, goal_id, body)
    except NotFound as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="fitness_goal", data={"goal": result})


@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: int, body: ConfirmRequest = Body(default=ConfirmRequest()), uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认删除健身目标"})
    try:
        _run_scoped(uid, service.delete_goal, uid, goal_id)
    except NotFound as exc:
        raise _not_found(exc) from exc
    return ApiResponse(status="fitness_goal_deleted", data={"id": goal_id})


@router.get("/constraints")
def constraints(uid: str = Depends(require_user)) -> ApiResponse:
    return ApiResponse(status="health_constraints", data={"health_constraints": _run_scoped(uid, service.list_constraints, uid)})


@router.post("/constraints", status_code=status.HTTP_201_CREATED)
def create_constraint(body: HealthConstraintCreate, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.create_constraint, uid, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="health_constraint", data={"health_constraint": result})


@router.patch("/constraints/{constraint_id}")
def update_constraint(constraint_id: int, body: HealthConstraintPatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.update_constraint, uid, constraint_id, body)
    except NotFound as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="health_constraint", data={"health_constraint": result})


@router.delete("/constraints/{constraint_id}")
def delete_constraint(constraint_id: int, body: ConfirmRequest = Body(default=ConfirmRequest()), uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认删除健康禁忌"})
    try:
        _run_scoped(uid, service.delete_constraint, uid, constraint_id)
    except NotFound as exc:
        raise _not_found(exc) from exc
    return ApiResponse(status="health_constraint_deleted", data={"id": constraint_id})

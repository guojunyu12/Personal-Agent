"""Authenticated P0-2 exercise, workout plan, session, and check-in APIs."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError

from app.auth import require_user
from app.data_access import NotFound, user_scope
from app.models import ApiResponse

from . import workout_service as service
from .schemas import ConfirmRequest
from .workout_schemas import (
    WorkoutPlanConfirmRequest,
    WorkoutPlanCreate,
    WorkoutPlanGenerateRequest,
    WorkoutPlanPatch,
    PlanStatus,
    WorkoutSessionFinish,
    WorkoutSessionStart,
    WorkoutSetLogCreate,
)

router = APIRouter(prefix="/api/fitness", tags=["fitness-workout"])


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "not_found", "message": "没有找到这条训练记录"})


def _conflict(message: str) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": "conflict", "message": message})


def _run_scoped(uid: str, fn, *args, **kwargs):
    with user_scope(uid):
        return fn(*args, **kwargs)


@router.get("/exercises")
def exercises(
    category: str | None = Query(default=None, max_length=64),
    target_muscles: str | None = Query(default=None, max_length=128),
    target_muscle: str | None = Query(default=None, max_length=64),
    equipment: str | None = Query(default=None, max_length=64),
    difficulty: str | None = Query(default=None, max_length=32),
    q: str | None = Query(default=None, max_length=128),
    uid: str = Depends(require_user),
) -> ApiResponse:
    result = _run_scoped(uid, service.list_exercises, category=category, target_muscles=target_muscles or target_muscle,
                         equipment=equipment, difficulty=difficulty, q=q)
    return ApiResponse(status="fitness_exercises", data={"exercises": result})


@router.get("/exercises/{exercise_id}")
def exercise_detail(exercise_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.get_exercise, exercise_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="fitness_exercise", data={"exercise": result})


@router.post("/workout-plans", status_code=status.HTTP_201_CREATED)
def create_plan(body: WorkoutPlanCreate, response: Response, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result, created = _run_scoped(uid, service.create_plan, uid, body)
    except IntegrityError as exc:
        raise _conflict("计划幂等键或训练日位置已被占用") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiResponse(status="workout_plan", data={"plan": result, "idempotent_replay": not created})


@router.post("/workout-plans/generate")
def generate_plan(body: WorkoutPlanGenerateRequest, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.generate_plan, uid, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="workout_plan_draft", data=result)


@router.post("/workout-plans/confirm")
def confirm_plan(body: WorkoutPlanConfirmRequest, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.confirm_plan, uid, body)
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="workout_plan_confirmed" if body.confirm else "workout_plan_draft_rejected", data=result)


@router.get("/workout-plans")
def plans(status_filter: PlanStatus | None = Query(default=None, alias="status"), uid: str = Depends(require_user)) -> ApiResponse:
    result = _run_scoped(uid, service.list_plans, uid, status=status_filter)
    return ApiResponse(status="workout_plans", data={"plans": result})


@router.get("/workout-plans/current")
def current_plan(uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.get_current_plan, uid)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="workout_plan", data={"plan": result})


@router.get("/workout-plans/{plan_id}")
def plan_detail(plan_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.get_plan, uid, plan_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="workout_plan", data={"plan": result})


@router.patch("/workout-plans/{plan_id}")
def update_plan(plan_id: int, body: WorkoutPlanPatch, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.update_plan, uid, plan_id, body)
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="workout_plan", data={"plan": result})


@router.post("/workout-plans/{plan_id}/revoke")
def revoke_plan(plan_id: int, body: ConfirmRequest, uid: str = Depends(require_user)) -> ApiResponse:
    if not body.confirm:
        raise HTTPException(409, detail={"code": "confirmation_required", "message": "请确认撤销训练计划"})
    try:
        result = _run_scoped(uid, service.revoke_plan, uid, plan_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="workout_plan_revoked", data={"plan": result})


@router.post("/workout-sessions", status_code=status.HTTP_201_CREATED)
def start_session(body: WorkoutSessionStart, response: Response, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result, created = _run_scoped(uid, service.start_session, uid, body)
    except IntegrityError as exc:
        raise _conflict("已有进行中的训练会话或幂等键已被占用") from exc
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _conflict(str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiResponse(status="workout_session", data={"session": result, "idempotent_replay": not created})


@router.get("/workout-sessions")
def sessions(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    uid: str = Depends(require_user),
) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.list_sessions, uid, date_from=date_from, date_to=date_to)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="workout_sessions", data={"sessions": result})


@router.get("/workout-sessions/{session_id}")
def session_detail(session_id: int, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.get_session, uid, session_id)
    except NotFound as exc:
        raise _not_found() from exc
    return ApiResponse(status="workout_session", data={"session": result})


@router.post("/workout-sessions/{session_id}/sets", status_code=status.HTTP_201_CREATED)
def log_set(session_id: int, body: WorkoutSetLogCreate, response: Response, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result, created = _run_scoped(uid, service.log_set, uid, session_id, body)
    except IntegrityError as exc:
        raise _conflict("动作打卡幂等键已被占用") from exc
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise _conflict(str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return ApiResponse(status="workout_set_logged", data={"set": result, "idempotent_replay": not created})


@router.post("/workout-sessions/{session_id}/finish")
def finish_session(session_id: int, body: WorkoutSessionFinish, uid: str = Depends(require_user)) -> ApiResponse:
    try:
        result = _run_scoped(uid, service.finish_session, uid, session_id, body)
    except NotFound as exc:
        raise _not_found() from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiResponse(status="workout_session_finished", data={"session": result})

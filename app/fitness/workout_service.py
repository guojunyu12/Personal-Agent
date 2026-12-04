"""Persistence and query services for the P0-2 workout domain."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import delete, select

from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal

from .workout_models import (
    ExerciseLibrary,
    WorkoutDay,
    WorkoutPlan,
    WorkoutPlanDraft,
    WorkoutPrescription,
    WorkoutSession,
    WorkoutSetLog,
    now,
)
from .workout_schemas import (
    ExerciseResponse,
    WorkoutDayInput,
    WorkoutPlanCreate,
    WorkoutPlanConfirmRequest,
    WorkoutPlanGenerateRequest,
    WorkoutPlanPatch,
    WorkoutPrescriptionInput,
    WorkoutSessionFinish,
    WorkoutSessionStart,
    WorkoutSetLogCreate,
)


_SEED_EXERCISES = (
    {
        "slug": "push-up",
        "name": "俯卧撑",
        "category": "strength",
        "target_muscles": ["chest", "shoulders", "triceps"],
        "equipment": ["bodyweight"],
        "difficulty": "beginner",
        "cautions": ["保持躯干稳定", "肩部疼痛时停止"],
        "steps": ["双手略宽于肩撑地", "收紧核心并屈肘下放", "推地回到起始位"],
    },
    {
        "slug": "bodyweight-squat",
        "name": "徒手深蹲",
        "category": "strength",
        "target_muscles": ["quads", "glutes", "core"],
        "equipment": ["bodyweight"],
        "difficulty": "beginner",
        "cautions": ["膝盖朝向脚尖", "疼痛时停止"],
        "steps": ["双脚与髋同宽站立", "髋部向后下蹲", "脚掌发力站起"],
    },
    {
        "slug": "dumbbell-row",
        "name": "单臂哑铃划船",
        "category": "strength",
        "target_muscles": ["back", "biceps"],
        "equipment": ["dumbbell", "bench"],
        "difficulty": "intermediate",
        "cautions": ["保持背部中立", "避免借力甩动"],
        "steps": ["一手扶凳保持稳定", "拉哑铃至身体侧面", "控制下放并重复"],
    },
    {
        "slug": "plank",
        "name": "平板支撑",
        "category": "core",
        "target_muscles": ["core", "shoulders"],
        "equipment": ["bodyweight", "mat"],
        "difficulty": "beginner",
        "cautions": ["不要塌腰", "呼吸保持自然"],
        "steps": ["前臂撑地", "收紧腹部和臀部", "保持身体成直线"],
    },
    {
        "slug": "barbell-deadlift",
        "name": "杠铃硬拉",
        "category": "strength",
        "target_muscles": ["hamstrings", "glutes", "back"],
        "equipment": ["barbell"],
        "difficulty": "advanced",
        "cautions": ["保持脊柱中立", "重量过大时停止"],
        "steps": ["杠铃贴近小腿", "髋膝协同发力站起", "控制杠铃回到地面"],
    },
)


def _audit_workout(uid: str, action: str, *, entity_id: int | str | None = None) -> None:
    """Write metadata-only audit traces; workout values never enter the trace."""
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id=f"fitness-workout:{action}",
            user_id=uid,
            intent="fitness_workout",
            tool=action,
            params={"entity_id": str(entity_id) if entity_id is not None else ""},
            result_summary="fitness workout operation completed",
        )
    except Exception:
        return


def _uid(user_id: str) -> str:
    value = str(user_id or "").strip()
    if not value:
        raise ValueError("user_id required")
    return value


def _json_list(raw: str | None) -> list[Any]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return value if isinstance(value, list) else []


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _seed_exercises() -> None:
    db.init_db()
    if db.ENGINE.dialect.name == "postgresql":
        # PostgreSQL reference rows are provisioned by the owner migration;
        # the runtime app role is intentionally read-only for this table.
        return
    with SessionLocal() as session, session.begin():
        existing = set(session.scalars(select(ExerciseLibrary.slug)).all())
        for item in _SEED_EXERCISES:
            if item["slug"] in existing:
                continue
            session.add(
                ExerciseLibrary(
                    slug=item["slug"],
                    name=item["name"],
                    category=item["category"],
                    target_muscles_json=json.dumps(item["target_muscles"], ensure_ascii=False),
                    equipment_json=json.dumps(item["equipment"], ensure_ascii=False),
                    difficulty=item["difficulty"],
                    cautions_json=json.dumps(item["cautions"], ensure_ascii=False),
                    steps_json=json.dumps(item["steps"], ensure_ascii=False),
                    source="system",
                )
            )


def _exercise_dict(row: ExerciseLibrary) -> dict[str, Any]:
    return {
        "id": row.id,
        "slug": row.slug,
        "name": row.name,
        "category": row.category,
        "target_muscles": _json_list(row.target_muscles_json),
        "equipment": _json_list(row.equipment_json),
        "difficulty": row.difficulty,
        "cautions": _json_list(row.cautions_json),
        "steps": _json_list(row.steps_json),
        "source": row.source,
    }


def list_exercises(*, category: str | None = None, target_muscles: str | None = None, equipment: str | None = None,
                   difficulty: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    _seed_exercises()
    category = category.strip().lower() if category else None
    target = target_muscles.strip().lower() if target_muscles else None
    equip = equipment.strip().lower() if equipment else None
    level = difficulty.strip().lower() if difficulty else None
    query = q.strip().lower() if q else None
    with SessionLocal() as session:
        rows = session.scalars(select(ExerciseLibrary).order_by(ExerciseLibrary.id.asc())).all()
    result = []
    for row in rows:
        item = _exercise_dict(row)
        if category and item["category"].lower() != category:
            continue
        if level and item["difficulty"].lower() != level:
            continue
        if target and not any(target == str(value).lower() for value in item["target_muscles"]):
            continue
        if equip and not any(equip == str(value).lower() for value in item["equipment"]):
            continue
        if query:
            haystack = " ".join([item["name"], item["slug"], item["category"], *item["target_muscles"]]).lower()
            if query not in haystack:
                continue
        result.append(item)
    return result


def get_exercise(exercise_id: int) -> dict[str, Any]:
    _seed_exercises()
    with SessionLocal() as session:
        row = session.get(ExerciseLibrary, exercise_id)
        if row is None:
            raise NotFound()
        return _exercise_dict(row)


def _validate_dates(start: date | None, end: date | None) -> None:
    if start and end and end < start:
        raise ValueError("end_date 不能早于 start_date")
    if end and start is None:
        raise ValueError("提供 end_date 时必须提供 start_date")


def _validate_prescription(session, item: WorkoutPrescriptionInput) -> None:
    if session.get(ExerciseLibrary, item.exercise_id) is None:
        raise ValueError(f"exercise_id 不存在: {item.exercise_id}")
    for exercise_id in item.alternatives:
        if session.get(ExerciseLibrary, exercise_id) is None:
            raise ValueError(f"替代动作不存在: {exercise_id}")


def _add_days(session, uid: str, plan_id: int, days: list[WorkoutDayInput], *, plan_version: int, source: str) -> None:
    seen: set[tuple[int, int]] = set()
    for day in days:
        position = (day.week_number, day.day_number)
        if position in seen:
            raise ValueError("同一计划的训练日不能重复")
        seen.add(position)
        row = WorkoutDay(
            user_id=uid,
            plan_id=plan_id,
            plan_version=plan_version,
            week_number=day.week_number,
            day_number=day.day_number,
            title=day.title,
            focus=day.focus,
            notes=day.notes,
            source=source,
        )
        session.add(row)
        session.flush()
        for item in day.prescriptions:
            _validate_prescription(session, item)
            session.add(
                WorkoutPrescription(
                    user_id=uid,
                    plan_id=plan_id,
                    day_id=row.id,
                    plan_version=plan_version,
                    exercise_id=item.exercise_id,
                    order_index=item.order_index,
                    sets=item.sets,
                    reps=item.reps,
                    duration_seconds=item.duration_seconds,
                    weight_kg=item.weight_kg,
                    rest_seconds=item.rest_seconds,
                    intensity=item.intensity,
                    notes=item.notes,
                    alternatives_json=json.dumps(item.alternatives),
                    source=source,
                )
            )
        session.flush()


def _prescription_dict(session, row: WorkoutPrescription) -> dict[str, Any]:
    exercise = session.get(ExerciseLibrary, row.exercise_id)
    return {
        "id": row.id,
        "exercise_id": row.exercise_id,
        "exercise": _exercise_dict(exercise) if exercise else None,
        "order_index": row.order_index,
        "sets": row.sets,
        "reps": row.reps,
        "duration_seconds": row.duration_seconds,
        "weight_kg": row.weight_kg,
        "rest_seconds": row.rest_seconds,
        "intensity": row.intensity,
        "notes": row.notes,
        "status": row.status,
        "source": row.source,
        "alternatives": _json_list(row.alternatives_json),
    }


def _plan_dict(session, row: WorkoutPlan) -> dict[str, Any]:
    days = session.scalars(
        select(WorkoutDay).where(
            WorkoutDay.plan_id == row.id,
            WorkoutDay.user_id == row.user_id,
            WorkoutDay.plan_version == row.version,
            WorkoutDay.status == "active",
        )
        .order_by(WorkoutDay.week_number.asc(), WorkoutDay.day_number.asc(), WorkoutDay.id.asc())
    ).all()
    return {
        "id": row.id,
        "title": row.title,
        "goal_type": row.goal_type,
        "cycle_weeks": row.cycle_weeks,
        "start_date": row.start_date.isoformat() if row.start_date else None,
        "end_date": row.end_date.isoformat() if row.end_date else None,
        "status": row.status,
        "version": row.version,
        "source": row.source,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "training_days": [
            {
                "id": day.id,
                "week_number": day.week_number,
                "day_number": day.day_number,
                "title": day.title,
                "focus": day.focus,
                "notes": day.notes,
                "status": day.status,
                "source": day.source,
                "prescriptions": [
                    _prescription_dict(session, item)
                    for item in session.scalars(
                        select(WorkoutPrescription).where(
                            WorkoutPrescription.day_id == day.id,
                            WorkoutPrescription.user_id == row.user_id,
                            WorkoutPrescription.plan_version == row.version,
                            WorkoutPrescription.status == "active",
                        ).order_by(WorkoutPrescription.order_index.asc(), WorkoutPrescription.id.asc())
                    ).all()
                ],
            }
            for day in days
        ],
    }


def create_plan(uid: str, payload: WorkoutPlanCreate) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        existing = session.scalar(select(WorkoutPlan).where(
            WorkoutPlan.user_id == uid, WorkoutPlan.idempotency_key == payload.idempotency_key
        ))
        if existing is not None:
            _audit_workout(uid, "fitness.plan.create.replay", entity_id=existing.id)
            return _plan_dict(session, existing), False
        _validate_dates(payload.start_date, payload.end_date)
        row = WorkoutPlan(
            user_id=uid,
            title=payload.title,
            goal_type=payload.goal_type,
            cycle_weeks=payload.cycle_weeks,
            start_date=payload.start_date,
            end_date=payload.end_date,
            status=payload.status,
            source=payload.source,
            idempotency_key=payload.idempotency_key,
        )
        session.add(row)
        session.flush()
        _add_days(session, uid, row.id, payload.training_days, plan_version=row.version, source=payload.source)
        _audit_workout(uid, "fitness.plan.create", entity_id=row.id)
        return _plan_dict(session, row), True


def list_plans(uid: str, *, status: str | None = None) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        stmt = select(WorkoutPlan).where(WorkoutPlan.user_id == uid).order_by(WorkoutPlan.updated_at.desc(), WorkoutPlan.id.desc())
        if status:
            stmt = stmt.where(WorkoutPlan.status == status)
        return [_plan_dict(session, row) for row in session.scalars(stmt).all()]


def get_plan(uid: str, plan_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(WorkoutPlan).where(WorkoutPlan.id == plan_id, WorkoutPlan.user_id == uid))
        if row is None:
            raise NotFound()
        return _plan_dict(session, row)


def get_current_plan(uid: str) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(WorkoutPlan).where(
            WorkoutPlan.user_id == uid, WorkoutPlan.status == "active"
        ).order_by(WorkoutPlan.updated_at.desc(), WorkoutPlan.id.desc()))
        if row is None:
            raise NotFound()
        return _plan_dict(session, row)


def generate_plan(uid: str, payload: WorkoutPlanGenerateRequest) -> dict[str, Any]:
    """Generate a validated draft from the user's profile and active goals.

    Generation never creates a WorkoutPlan row; confirmation is a separate,
    idempotent write operation.
    """
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        existing = session.scalar(select(WorkoutPlanDraft).where(
            WorkoutPlanDraft.user_id == uid, WorkoutPlanDraft.draft_key == payload.idempotency_key
        ))
        if existing is not None:
            _audit_workout(uid, "fitness.plan.generate.replay", entity_id=existing.id)
            result = {
                "draft_key": existing.draft_key,
                "status": existing.status,
                "needs_confirmation": existing.status == "draft",
                "plan": json.loads(existing.payload_json),
            }
            try:
                from .knowledge_service import citations_for
                facts = citations_for(uid, ["训练动作规范", "训练安全提示"], top_k=4)
            except Exception:
                facts = []
            result["knowledge_facts"] = facts
            result["citations"] = facts
            return result

    from .service import get_profile, list_goals

    profile = get_profile(uid).get("profile") or {}
    goals = list_goals(uid)
    goal_type = payload.goal_type or profile.get("primary_goal")
    if goal_type not in {"fat_loss", "muscle_gain", "strength", "fitness", "recovery", "maintenance", "other"}:
        active_goal = next((item for item in goals if item.get("status") == "active"), None)
        goal_type = (active_goal or {}).get("goal_type") or "fitness"
    title = payload.title or f"{goal_type}一周训练计划"
    frequency = profile.get("training_frequency_per_week")
    try:
        frequency = max(1, min(int(frequency), 7))
    except (TypeError, ValueError):
        frequency = 3
    _seed_exercises()
    with SessionLocal() as session:
        exercise_ids = session.scalars(select(ExerciseLibrary.id).order_by(ExerciseLibrary.id.asc())).all()
    if not exercise_ids:
        raise ValueError("动作库为空，暂时无法生成训练计划")
    days = []
    for index in range(frequency):
        exercise_id = exercise_ids[index % len(exercise_ids)]
        days.append({
            "week_number": 1,
            "day_number": index + 1,
            "title": f"第{index + 1}天训练",
            "focus": "全身基础训练",
            "prescriptions": [{
                "exercise_id": exercise_id,
                "sets": 3,
                "reps": 8,
                "rest_seconds": 90,
                "intensity": "RPE 6-7",
            }],
        })
    draft_payload = WorkoutPlanCreate.model_validate({
        "title": title,
        "goal_type": goal_type,
        "cycle_weeks": payload.cycle_weeks,
        "start_date": payload.start_date,
        "end_date": payload.end_date,
        "status": "draft",
        "source": "agent",
        "idempotency_key": f"draft:{payload.idempotency_key}",
        "training_days": days,
    }).model_dump(mode="json")
    with SessionLocal() as session, session.begin():
        row = WorkoutPlanDraft(
            user_id=uid,
            draft_key=payload.idempotency_key,
            payload_json=json.dumps(draft_payload, ensure_ascii=False),
            status="draft",
            source="agent",
        )
        session.add(row)
        session.flush()
        _audit_workout(uid, "fitness.plan.generate", entity_id=row.id)
    result = {
        "draft_key": payload.idempotency_key,
        "status": "draft",
        "needs_confirmation": True,
        "plan": draft_payload,
    }
    try:
        from .knowledge_service import citations_for
        facts = citations_for(uid, ["训练动作规范", "训练安全提示"], top_k=4)
    except Exception:
        facts = []
    result["knowledge_facts"] = facts
    result["citations"] = facts
    return result


def confirm_plan(uid: str, payload: WorkoutPlanConfirmRequest) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(WorkoutPlanDraft).where(
            WorkoutPlanDraft.user_id == uid, WorkoutPlanDraft.draft_key == payload.draft_key
        ))
        if row is None:
            raise NotFound()
        if not payload.confirm:
            row.status = "rejected"
            row.updated_at = now()
            _audit_workout(uid, "fitness.plan.draft.reject", entity_id=row.id)
            return {"draft_key": row.draft_key, "status": row.status, "needs_confirmation": False}
        draft_payload = json.loads(row.payload_json)

    plan_payload = WorkoutPlanCreate.model_validate(draft_payload)
    plan_payload = plan_payload.model_copy(update={
        "status": "active",
        "idempotency_key": payload.idempotency_key or plan_payload.idempotency_key,
    })
    plan, _ = create_plan(uid, plan_payload)
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(WorkoutPlanDraft).where(
            WorkoutPlanDraft.user_id == uid, WorkoutPlanDraft.draft_key == payload.draft_key
        ))
        if row is not None:
            row.status = "confirmed"
            row.updated_at = now()
            _audit_workout(uid, "fitness.plan.draft.confirm", entity_id=row.id)
    return {"draft_key": payload.draft_key, "status": "confirmed", "needs_confirmation": False, "plan": plan}


def revoke_plan(uid: str, plan_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(WorkoutPlan).where(WorkoutPlan.id == plan_id, WorkoutPlan.user_id == uid))
        if row is None:
            raise NotFound()
        row.status = "archived"
        row.updated_at = now()
        _audit_workout(uid, "fitness.plan.revoke", entity_id=row.id)
        return _plan_dict(session, row)


def update_plan(uid: str, plan_id: int, payload: WorkoutPlanPatch) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    values = payload.model_dump(exclude_unset=True, exclude={"user_id", "training_days"})
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(WorkoutPlan).where(WorkoutPlan.id == plan_id, WorkoutPlan.user_id == uid))
        if row is None:
            raise NotFound()
        request_key = values.pop("idempotency_key", None)
        if request_key and row.last_update_key == request_key:
            _audit_workout(uid, "fitness.plan.update.replay", entity_id=row.id)
            return _plan_dict(session, row)
        start = values.get("start_date", row.start_date)
        end = values.get("end_date", row.end_date)
        _validate_dates(start, end)
        for key, value in values.items():
            setattr(row, key, value)
        if payload.training_days is not None:
            row.version = int(row.version or 1) + 1
            _add_days(session, uid, row.id, payload.training_days, plan_version=row.version, source=row.source or "user")
        if request_key:
            row.last_update_key = request_key
        row.updated_at = now()
        session.flush()
        _audit_workout(uid, "fitness.plan.update", entity_id=row.id)
        return _plan_dict(session, row)


def _session_dict(session, row: WorkoutSession) -> dict[str, Any]:
    logs = session.scalars(select(WorkoutSetLog).where(
        WorkoutSetLog.session_id == row.id, WorkoutSetLog.user_id == row.user_id
    ).order_by(WorkoutSetLog.set_number.asc(), WorkoutSetLog.id.asc())).all()
    return {
        "id": row.id,
        "plan_id": row.plan_id,
        "training_day_id": row.training_day_id,
        "status": row.status,
        "started_at": _iso(row.started_at),
        "ended_at": _iso(row.ended_at),
        "duration_seconds": row.duration_seconds,
        "fatigue_rpe": row.fatigue_rpe,
        "completion_rate": row.completion_rate,
        "notes": row.notes,
        "source": row.source,
        "sets": [
            {
                "id": item.id,
                "prescription_id": item.prescription_id,
                "exercise_id": item.exercise_id,
                "set_number": item.set_number,
                "completed": bool(item.completed),
                "reps": item.reps,
                "duration_seconds": item.duration_seconds,
                "weight_kg": item.weight_kg,
                "rpe": item.rpe,
                "notes": item.notes,
                "status": item.status,
                "source": item.source,
                "created_at": _iso(item.created_at),
            }
            for item in logs
        ],
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def start_session(uid: str, payload: WorkoutSessionStart) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        existing = session.scalar(select(WorkoutSession).where(
            WorkoutSession.user_id == uid, WorkoutSession.idempotency_key == payload.idempotency_key
        ))
        if existing is not None:
            _audit_workout(uid, "fitness.session.start.replay", entity_id=existing.id)
            return _session_dict(session, existing), False
        if session.scalar(select(WorkoutSession.id).where(
            WorkoutSession.user_id == uid, WorkoutSession.status == "in_progress"
        )) is not None:
            raise ValueError("已有进行中的训练会话")
        if payload.training_day_id is not None:
            day = session.scalar(select(WorkoutDay).where(WorkoutDay.id == payload.training_day_id, WorkoutDay.user_id == uid))
            if day is None:
                raise NotFound()
            if payload.plan_id is None:
                raise ValueError("training_day_id 必须与 plan_id 一起提供")
            if payload.plan_id is not None and day.plan_id != payload.plan_id:
                raise ValueError("training_day_id 不属于 plan_id")
        if payload.plan_id is not None and session.scalar(select(WorkoutPlan.id).where(
            WorkoutPlan.id == payload.plan_id, WorkoutPlan.user_id == uid
        )) is None:
            raise NotFound()
        started = payload.started_at or now()
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        else:
            started = started.astimezone(timezone.utc)
        row = WorkoutSession(
            user_id=uid,
            plan_id=payload.plan_id,
            training_day_id=payload.training_day_id,
            status="in_progress",
            active_slot="active",
            idempotency_key=payload.idempotency_key,
            started_at=started,
            notes=payload.notes,
            source="user",
        )
        session.add(row)
        session.flush()
        _audit_workout(uid, "fitness.session.start", entity_id=row.id)
        return _session_dict(session, row), True


def list_sessions(uid: str, *, date_from: date | None = None, date_to: date | None = None) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    if date_from and date_to and date_to < date_from:
        raise ValueError("date_to 不能早于 date_from")
    with SessionLocal() as session:
        rows = session.scalars(select(WorkoutSession).where(WorkoutSession.user_id == uid).order_by(WorkoutSession.started_at.desc(), WorkoutSession.id.desc())).all()
        result = []
        for row in rows:
            started = row.started_at.date() if row.started_at else None
            if date_from and (started is None or started < date_from):
                continue
            if date_to and (started is None or started > date_to):
                continue
            result.append(_session_dict(session, row))
        return result


def get_session(uid: str, session_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(WorkoutSession).where(WorkoutSession.id == session_id, WorkoutSession.user_id == uid))
        if row is None:
            raise NotFound()
        return _session_dict(session, row)


def log_set(uid: str, session_id: int, payload: WorkoutSetLogCreate) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        workout = session.scalar(select(WorkoutSession).where(
            WorkoutSession.id == session_id, WorkoutSession.user_id == uid
        ))
        if workout is None:
            raise NotFound()
        if workout.status != "in_progress":
            raise ValueError("训练会话已结束，不能继续打卡")
        existing = session.scalar(select(WorkoutSetLog).where(
            WorkoutSetLog.session_id == session_id, WorkoutSetLog.idempotency_key == payload.idempotency_key
        ))
        if existing is not None:
            _audit_workout(uid, "fitness.session.set.replay", entity_id=existing.id)
            return {
                "id": existing.id, "session_id": existing.session_id, "prescription_id": existing.prescription_id,
                "exercise_id": existing.exercise_id, "set_number": existing.set_number, "completed": bool(existing.completed),
                "reps": existing.reps, "duration_seconds": existing.duration_seconds, "weight_kg": existing.weight_kg,
                "rpe": existing.rpe, "notes": existing.notes, "status": existing.status, "source": existing.source,
                "created_at": _iso(existing.created_at),
            }, False
        if session.get(ExerciseLibrary, payload.exercise_id) is None:
            raise ValueError("exercise_id 不存在")
        if payload.prescription_id is not None:
            prescription = session.scalar(select(WorkoutPrescription).where(
                WorkoutPrescription.id == payload.prescription_id, WorkoutPrescription.user_id == uid
            ))
            if prescription is None or prescription.exercise_id != payload.exercise_id:
                raise ValueError("prescription_id 与 exercise_id 不匹配")
            if workout.training_day_id is None or prescription.day_id != workout.training_day_id:
                raise ValueError("处方不属于当前训练日")
            if workout.plan_id is not None and prescription.plan_id != workout.plan_id:
                raise ValueError("处方不属于当前训练计划")
            if payload.set_number > prescription.sets:
                raise ValueError("set_number 超出动作处方组数")
        duplicate_stmt = select(WorkoutSetLog.id).where(
            WorkoutSetLog.session_id == session_id,
            WorkoutSetLog.user_id == uid,
            WorkoutSetLog.exercise_id == payload.exercise_id,
            WorkoutSetLog.set_number == payload.set_number,
        )
        if payload.prescription_id is None:
            duplicate_stmt = duplicate_stmt.where(WorkoutSetLog.prescription_id.is_(None))
        else:
            duplicate_stmt = duplicate_stmt.where(WorkoutSetLog.prescription_id == payload.prescription_id)
        if session.scalar(duplicate_stmt) is not None:
            raise ValueError("同一训练组次不能重复记录")
        row = WorkoutSetLog(
            user_id=uid, session_id=session_id, prescription_id=payload.prescription_id,
            exercise_id=payload.exercise_id, set_number=payload.set_number, completed=payload.completed,
            reps=payload.reps, duration_seconds=payload.duration_seconds, weight_kg=payload.weight_kg,
            rpe=payload.rpe, notes=payload.notes, idempotency_key=payload.idempotency_key,
            source="user",
        )
        session.add(row)
        session.flush()
        _audit_workout(uid, "fitness.session.set", entity_id=row.id)
        result = {
            "id": row.id, "session_id": row.session_id, "prescription_id": row.prescription_id,
            "exercise_id": row.exercise_id, "set_number": row.set_number, "completed": bool(row.completed),
            "reps": row.reps, "duration_seconds": row.duration_seconds, "weight_kg": row.weight_kg,
            "rpe": row.rpe, "notes": row.notes, "status": row.status, "source": row.source,
            "created_at": _iso(row.created_at),
        }
        return result, True


def finish_session(uid: str, session_id: int, payload: WorkoutSessionFinish) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(WorkoutSession).where(WorkoutSession.id == session_id, WorkoutSession.user_id == uid))
        if row is None:
            raise NotFound()
        if row.status != "in_progress":
            if row.status == "completed":
                return _session_dict(session, row)
            raise ValueError("训练会话当前不能结束")
        ended = payload.ended_at or now()
        if ended.tzinfo is None:
            ended = ended.replace(tzinfo=timezone.utc)
        else:
            ended = ended.astimezone(timezone.utc)
        started_at = row.started_at
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)
        if ended < started_at:
            raise ValueError("ended_at 不能早于 started_at")
        duration = payload.duration_seconds
        if duration is None:
            duration = max(1, int((ended - started_at).total_seconds()))
        logs = session.scalars(select(WorkoutSetLog).where(
            WorkoutSetLog.session_id == row.id, WorkoutSetLog.user_id == uid
        )).all()
        expected = 0
        if row.training_day_id is not None:
            expected = sum(session.scalars(select(WorkoutPrescription.sets).where(
                WorkoutPrescription.day_id == row.training_day_id, WorkoutPrescription.user_id == uid
            )).all())
        total = expected or len(logs)
        completed = sum(1 for item in logs if item.completed)
        row.status = "completed"
        row.ended_at = ended
        row.duration_seconds = duration
        row.fatigue_rpe = payload.fatigue_rpe
        row.completion_rate = min(1.0, round(completed / total, 4)) if total else 0.0
        row.active_slot = None
        if payload.notes is not None:
            row.notes = payload.notes
        row.updated_at = now()
        session.flush()
        _audit_workout(uid, "fitness.session.finish", entity_id=row.id)
        return _session_dict(session, row)

"""User-scoped persistence for the P0-1 fitness profile domain."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import delete, select

from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal

from .models import FitnessGoal, FitnessProfile, HealthConstraint, now
from .schemas import (
    FitnessGoalCreate,
    FitnessGoalPatch,
    FitnessProfilePatch,
    HealthConstraintCreate,
    HealthConstraintInput,
    HealthConstraintPatch,
)

LIST_COLUMNS = {
    "equipment": "equipment_json",
    "preferred_exercises": "preferred_exercises_json",
    "dietary_preferences": "dietary_preferences_json",
}
PROFILE_FIELDS = {
    "age",
    "gender",
    "height_cm",
    "weight_kg",
    "body_fat_pct",
    "primary_goal",
    "training_experience",
    "training_frequency_per_week",
    "available_minutes",
    "equipment",
    "preferred_exercises",
    "dietary_preferences",
    "timezone",
    "source",
}


def _uid(user_id: str) -> str:
    value = str(user_id or "").strip()
    if not value:
        raise ValueError("user_id required")
    return value


def _json_list(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return [str(item) for item in value] if isinstance(value, list) else []


def _profile_dict(row: FitnessProfile | None) -> dict[str, Any]:
    if row is None:
        return {}
    return {
        "id": row.id,
        "age": row.age,
        "gender": row.gender,
        "height_cm": row.height_cm,
        "weight_kg": row.weight_kg,
        "body_fat_pct": row.body_fat_pct,
        "primary_goal": row.primary_goal,
        "training_experience": row.training_experience,
        "training_frequency_per_week": row.training_frequency_per_week,
        "available_minutes": row.available_minutes,
        "equipment": _json_list(row.equipment_json),
        "preferred_exercises": _json_list(row.preferred_exercises_json),
        "dietary_preferences": _json_list(row.dietary_preferences_json),
        "timezone": row.timezone,
        "source": row.source,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _goal_dict(row: FitnessGoal) -> dict[str, Any]:
    return {
        "id": row.id,
        "goal_type": row.goal_type,
        "target_value": row.target_value,
        "unit": row.unit,
        "start_date": row.start_date.isoformat() if row.start_date else None,
        "end_date": row.end_date.isoformat() if row.end_date else None,
        "status": row.status,
        "notes": row.notes,
        "source": row.source,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _constraint_dict(row: HealthConstraint) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "value": row.value,
        "severity": row.severity,
        "active": bool(row.active),
        "source": row.source,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _audit(uid: str, action: str, *, entity_id: int | str | None = None, fields: list[str] | None = None) -> None:
    """Record metadata only; health values never enter the trace payload."""
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id=f"fitness-api:{action}",
            user_id=uid,
            intent="fitness_profile",
            tool=action,
            params={"entity_id": str(entity_id) if entity_id is not None else "", "fields": sorted(fields or [])},
            result_summary="fitness profile operation completed",
        )
    except Exception:
        # Audit must not make an explicit user write fail; the trace writer has
        # its own error accounting and will retry/backfill where configured.
        return


def _constraints_for(session, uid: str) -> list[HealthConstraint]:
    return list(
        session.scalars(
            select(HealthConstraint)
            .where(HealthConstraint.user_id == uid)
            .order_by(HealthConstraint.id.asc())
        )
    )


def _sync_constraints(session, uid: str, values: list[HealthConstraintInput]) -> list[HealthConstraint]:
    session.execute(delete(HealthConstraint).where(HealthConstraint.user_id == uid))
    rows = [
        HealthConstraint(
            user_id=uid,
            kind=item.kind,
            value=item.value,
            severity=item.severity,
            active=item.active,
            source=item.source,
        )
        for item in values
    ]
    session.add_all(rows)
    session.flush()
    return rows


def get_profile(uid: str) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(select(FitnessProfile).where(FitnessProfile.user_id == uid))
        constraints = [_constraint_dict(r) for r in _constraints_for(session, uid)]
        profile = _profile_dict(row)
        if profile:
            profile["health_constraints"] = constraints
            return {"profile": profile}
        return {"profile": {}, "health_constraints": constraints}


def update_profile(uid: str, patch: FitnessProfilePatch) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    values = patch.model_dump(exclude_unset=True, exclude={"user_id", "health_constraints"})
    constraint_values = patch.health_constraints
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessProfile).where(FitnessProfile.user_id == uid))
        if row is None:
            row = FitnessProfile(user_id=uid, created_at=now(), updated_at=now())
            session.add(row)
        for field in PROFILE_FIELDS:
            if field not in values:
                continue
            value = values[field]
            if field in LIST_COLUMNS:
                setattr(row, LIST_COLUMNS[field], json.dumps(value or [], ensure_ascii=False))
            else:
                setattr(row, field, value)
        row.updated_at = now()
        session.flush()
        if constraint_values is not None:
            _sync_constraints(session, uid, constraint_values)
        session.flush()
        result = {"profile": _profile_dict(row), "health_constraints": [_constraint_dict(r) for r in _constraints_for(session, uid)]}
    _audit(uid, "fitness.profile.update", fields=list(values) + (["health_constraints"] if constraint_values is not None else []))
    result["profile"]["health_constraints"] = result.pop("health_constraints")
    return result


def forget_profile(uid: str) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        session.execute(delete(HealthConstraint).where(HealthConstraint.user_id == uid))
        session.execute(delete(FitnessGoal).where(FitnessGoal.user_id == uid))
        session.execute(delete(FitnessProfile).where(FitnessProfile.user_id == uid))
    _audit(uid, "fitness.profile.forget")
    return {"profile": {}, "goals": [], "health_constraints": []}


def list_goals(uid: str) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        rows = session.scalars(select(FitnessGoal).where(FitnessGoal.user_id == uid).order_by(FitnessGoal.id.desc())).all()
        return [_goal_dict(row) for row in rows]


def create_goal(uid: str, payload: FitnessGoalCreate) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    values = payload.model_dump(exclude={"user_id"})
    with SessionLocal() as session, session.begin():
        row = FitnessGoal(user_id=uid, **values)
        session.add(row)
        session.flush()
        result = _goal_dict(row)
    _audit(uid, "fitness.goal.create", entity_id=result["id"], fields=list(values))
    return result


def update_goal(uid: str, goal_id: int, payload: FitnessGoalPatch) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    values = payload.model_dump(exclude_unset=True, exclude={"user_id"})
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessGoal).where(FitnessGoal.id == goal_id, FitnessGoal.user_id == uid))
        if row is None:
            raise NotFound()
        for key, value in values.items():
            setattr(row, key, value)
        if row.start_date and row.end_date and row.end_date < row.start_date:
            raise ValueError("end_date 不能早于 start_date")
        row.updated_at = now()
        session.flush()
        result = _goal_dict(row)
    _audit(uid, "fitness.goal.update", entity_id=goal_id, fields=list(values))
    return result


def delete_goal(uid: str, goal_id: int) -> None:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(FitnessGoal).where(FitnessGoal.id == goal_id, FitnessGoal.user_id == uid))
        if row is None:
            raise NotFound()
        session.delete(row)
    _audit(uid, "fitness.goal.delete", entity_id=goal_id)


def list_constraints(uid: str) -> list[dict[str, Any]]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        return [_constraint_dict(row) for row in _constraints_for(session, uid)]


def create_constraint(uid: str, payload: HealthConstraintCreate) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    values = payload.model_dump(exclude={"user_id"})
    with SessionLocal() as session, session.begin():
        row = HealthConstraint(user_id=uid, **values)
        session.add(row)
        session.flush()
        result = _constraint_dict(row)
    _audit(uid, "fitness.constraint.create", entity_id=result["id"], fields=list(values))
    return result


def update_constraint(uid: str, constraint_id: int, payload: HealthConstraintPatch) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    values = payload.model_dump(exclude_unset=True, exclude={"user_id"})
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(HealthConstraint).where(HealthConstraint.id == constraint_id, HealthConstraint.user_id == uid))
        if row is None:
            raise NotFound()
        for key, value in values.items():
            setattr(row, key, value)
        row.updated_at = now()
        session.flush()
        result = _constraint_dict(row)
    _audit(uid, "fitness.constraint.update", entity_id=constraint_id, fields=list(values))
    return result


def delete_constraint(uid: str, constraint_id: int) -> None:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(select(HealthConstraint).where(HealthConstraint.id == constraint_id, HealthConstraint.user_id == uid))
        if row is None:
            raise NotFound()
        session.delete(row)
    _audit(uid, "fitness.constraint.delete", entity_id=constraint_id)

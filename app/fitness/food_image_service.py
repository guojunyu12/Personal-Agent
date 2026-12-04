"""Food photo references and confirmable vision drafts.

This module deliberately does not persist image bytes.  A caller uploads an
image to its own short-lived/object-storage layer and sends an opaque reference
plus a SHA-256 digest here.  Vision output is a draft until a user confirms it.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import select

from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal
from app.gateway import llm_gateway

from .nutrition_models import (
    FoodImageReference,
    FoodRecognitionDraft,
    IngredientLibrary,
    MealLog,
    now,
)
from .nutrition_schemas import (
    FoodImageReferenceCreate,
    FoodRecognitionConfirm,
    FoodRecognitionRequest,
    FoodVisionCandidate,
    FoodVisionOutput,
)
from .nutrition_service import _ingredient_dict, _json, _log_dict, _nutrient, _seed, _uid


def _safe_json(raw: str | None, default: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, json.JSONDecodeError):
        return default
    return value


def _audit(uid: str, action: str, entity_id: int | str | None = None) -> None:
    """Audit metadata only; never include image references or health content."""
    try:
        from app.agent.harness.traces import record_step

        record_step(
            thread_id=f"fitness-food-image:{action}",
            user_id=uid,
            intent="fitness_food_image",
            tool=action,
            params={"entity_id": str(entity_id or "")},
            result_summary="food image operation completed",
        )
    except Exception:
        return


def _image_dict(row: FoodImageReference) -> dict[str, Any]:
    return {
        "id": row.id,
        "sha256": row.sha256,
        "content_type": row.content_type,
        "size_bytes": row.size_bytes,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _durable_ref(value: str) -> str:
    """Strip query/fragment credentials from a persisted HTTPS reference."""
    if value.lower().startswith("https://"):
        parsed = urlsplit(value)
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))[:512]
    return value[:512]


def create_image_reference(uid: str, payload: FoodImageReferenceCreate) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        existing = session.scalar(
            select(FoodImageReference).where(
                FoodImageReference.user_id == uid,
                FoodImageReference.idempotency_key == payload.idempotency_key,
            )
        )
        if existing:
            return _image_dict(existing), False
        row = FoodImageReference(
            user_id=uid,
            image_ref=_durable_ref(payload.image_ref),
            sha256=payload.sha256,
            content_type=payload.content_type,
            size_bytes=payload.size_bytes,
            idempotency_key=payload.idempotency_key,
        )
        session.add(row)
        session.flush()
        result = _image_dict(row)
        image_id = row.id
    _audit(uid, "food_image.reference.create", image_id)
    return result, True


def get_image_reference(uid: str, image_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(
            select(FoodImageReference).where(
                FoodImageReference.id == image_id,
                FoodImageReference.user_id == uid,
            )
        )
        if row is None:
            raise NotFound()
        return _image_dict(row)


def _draft_dict(row: FoodRecognitionDraft) -> dict[str, Any]:
    return {
        "id": row.id,
        "image_id": row.image_id,
        "status": row.status,
        "candidates": _safe_json(row.candidates_json, []),
        "nutrition_summary": _safe_json(row.nutrition_summary_json, {}),
        "needs_confirmation": _safe_json(row.needs_confirmation_json, []),
        "notes": row.notes,
        "vision_mode": row.vision_mode,
        "meal_log_id": row.meal_log_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _fallback_vision() -> dict[str, Any]:
    return {
        "candidates": [],
        "notes": "暂时无法自动识别，请从食材库手动选择并确认份量。",
    }


def _vision_output(image: FoodImageReference, transient_image_url: str | None = None) -> tuple[FoodVisionOutput, str]:
    """Call the configured vision role with only an opaque reference.

    The gateway may run a real model, mock mode, or a sanitized fallback.  The
    image itself is never copied into the prompt or persisted by this service.
    """
    system = (
        "你是健身饮食图片识别助手。只输出 JSON，格式为 "
        '{"candidates":[{"name":"中文食材名","estimated_grams":100,"confidence":0.8}],"notes":""}。'
        "只能给出候选名称和估算克重，不要编造营养值；用户确认前不得视为正式记录。"
    )
    # The URL/data URI is supplied as a transient multimodal part to the
    # gateway, never interpolated into text prompts or audit metadata.
    user = "请识别这张临时图片中的可见食材候选。若无法查看图片，返回空 candidates，并提示用户手动确认。"
    image_url = transient_image_url or (image.image_ref if image.image_ref.startswith("https://") else None)
    if not image_url:
        # An opaque client-upload handle is useful for later confirmation but
        # cannot be fetched by the model. Avoid a text-only hallucination.
        return FoodVisionOutput.model_validate(_fallback_vision()), "mock"
    raw: dict[str, Any]
    try:
        vision_call = getattr(llm_gateway, "vision_json", None)
        if vision_call is None:
            raw = llm_gateway.chat_json(
                system, user, fallback=_fallback_vision(), task="vision", timeout=30, max_tokens=800
            )
        else:
            raw = vision_call(
                system,
                user,
                # An opaque client-upload reference is intentionally not sent
                # as a multimodal URL: it is only a durable hash/reference.
                # Without a transient URL this request safely falls back to
                # mock/manual review instead of asking the model to fetch an
                # invalid or private object-storage handle.
                image_url=image_url,
                fallback=_fallback_vision(),
                timeout=30,
                max_tokens=800,
                response_model=FoodVisionOutput,
            )
    except Exception:
        raw = {**_fallback_vision(), "_mode": "mock_fallback"}
    mode = str(raw.get("_mode") or "")
    if mode not in {"live", "mock", "mock_fallback", "override"}:
        mode = "live" if llm_gateway.runtime_reliability().get("real_call_success") is True else "mock"
    try:
        return FoodVisionOutput.model_validate(raw), mode
    except Exception:
        return FoodVisionOutput.model_validate(_fallback_vision()), "mock_fallback"


def _match_ingredient(session, name: str) -> IngredientLibrary | None:
    needle = name.strip().lower()
    if not needle:
        return None
    rows = session.scalars(select(IngredientLibrary).order_by(IngredientLibrary.id)).all()
    exact = next((row for row in rows if row.name_zh.strip().lower() == needle or row.slug.lower() == needle), None)
    return exact or next((row for row in rows if needle in row.name_zh.lower() or row.name_zh.lower() in needle), None)


def recognize_image(uid: str, image_id: int, payload: FoodRecognitionRequest) -> tuple[dict[str, Any], bool]:
    uid = _uid(uid)
    _seed()
    db.init_db()
    with SessionLocal() as session, session.begin():
        image = session.scalar(
            select(FoodImageReference).where(
                FoodImageReference.id == image_id,
                FoodImageReference.user_id == uid,
            )
        )
        if image is None:
            raise NotFound()
        existing = session.scalar(
            select(FoodRecognitionDraft).where(
                FoodRecognitionDraft.user_id == uid,
                FoodRecognitionDraft.image_id == image_id,
                FoodRecognitionDraft.idempotency_key == payload.idempotency_key,
            )
        )
        if existing:
            return _draft_dict(existing), False

        model_output, mode = _vision_output(image, payload.transient_image_url)
        candidates: list[dict[str, Any]] = []
        totals = {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0}
        needs: list[str] = []
        for candidate in model_output.candidates:
            ingredient = _match_ingredient(session, candidate.name)
            grams = candidate.estimated_grams
            needs_item_confirmation = not bool(
                ingredient and grams and candidate.confidence >= 0.5
            )
            entry: dict[str, Any] = {
                "name": candidate.name,
                "estimated_grams": grams,
                "confidence": candidate.confidence,
                "ingredient_id": ingredient.id if ingredient else None,
                "nutrition_source": "ingredient_library" if ingredient and grams else "待人工选择食材库",
                "needs_confirmation": needs_item_confirmation,
            }
            if ingredient and grams:
                values = _nutrient(ingredient, grams)
                entry["name_zh"] = ingredient.name_zh
                entry["nutrition"] = values
                for key, value in values.items():
                    totals[key] += value
            if needs_item_confirmation:
                needs.append(candidate.name if not ingredient else f"{candidate.name}份量")
            candidates.append(entry)
        if not candidates:
            needs.extend(["食材", "份量"])
        totals = {key: round(value, 2) for key, value in totals.items()}
        row = FoodRecognitionDraft(
            user_id=uid,
            image_id=image_id,
            candidates_json=json.dumps(candidates, ensure_ascii=False),
            nutrition_summary_json=json.dumps(totals, ensure_ascii=False),
            needs_confirmation_json=json.dumps(list(dict.fromkeys(needs)), ensure_ascii=False),
            notes=model_output.notes or "请确认食材和份量后再写入饮食打卡。",
            vision_mode=mode,
            idempotency_key=payload.idempotency_key,
        )
        session.add(row)
        image.status = "recognized"
        session.flush()
        result = _draft_dict(row)
        draft_id = row.id
    _audit(uid, "food_image.recognition.create", draft_id)
    return result, True


def get_draft(uid: str, draft_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session:
        row = session.scalar(
            select(FoodRecognitionDraft).where(
                FoodRecognitionDraft.id == draft_id,
                FoodRecognitionDraft.user_id == uid,
            )
        )
        if row is None:
            raise NotFound()
        return _draft_dict(row)


def confirm_draft(uid: str, draft_id: int, payload: FoodRecognitionConfirm) -> tuple[dict[str, Any], dict[str, Any], bool]:
    uid = _uid(uid)
    _seed()
    db.init_db()
    with SessionLocal() as session, session.begin():
        draft = session.scalar(
            select(FoodRecognitionDraft).where(
                FoodRecognitionDraft.id == draft_id,
                FoodRecognitionDraft.user_id == uid,
            )
        )
        if draft is None:
            raise NotFound()
        if draft.status == "confirmed" and draft.meal_log_id:
            old = session.scalar(select(MealLog).where(MealLog.id == draft.meal_log_id, MealLog.user_id == uid))
            if old:
                return _log_dict(old), _draft_dict(draft), False
        if draft.status != "draft":
            raise ValueError("这份识别草稿已结束，不能再次确认")
        image = session.scalar(
            select(FoodImageReference).where(
                FoodImageReference.id == draft.image_id,
                FoodImageReference.user_id == uid,
            )
        )
        if image is None:
            raise NotFound()
        totals = {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0}
        for item in payload.items:
            ingredient = session.get(IngredientLibrary, item.ingredient_id)
            if ingredient is None:
                raise NotFound()
            values = _nutrient(ingredient, item.grams)
            for key, value in values.items():
                totals[key] += value
        existing_log = session.scalar(
            select(MealLog).where(
                MealLog.user_id == uid,
                MealLog.idempotency_key == payload.idempotency_key,
            )
        )
        if existing_log:
            draft.status = "confirmed"
            draft.meal_log_id = existing_log.id
            draft.updated_at = now()
            return _log_dict(existing_log), _draft_dict(draft), False
        log = MealLog(
            user_id=uid,
            log_date=payload.log_date,
            meal_type=payload.meal_type,
            actual_calories=round(totals["calories"], 2),
            actual_protein_g=round(totals["protein_g"], 2),
            actual_carbs_g=round(totals["carbs_g"], 2),
            actual_fat_g=round(totals["fat_g"], 2),
            portion_grams=payload.portion_grams or sum(item.grams for item in payload.items),
            image_ref=image.image_ref,
            notes=payload.notes,
            completed=payload.completed,
            status="recorded",
            idempotency_key=payload.idempotency_key,
            source="user",
        )
        session.add(log)
        session.flush()
        draft.status = "confirmed"
        draft.meal_log_id = log.id
        draft.updated_at = now()
        result_log = _log_dict(log)
        result_draft = _draft_dict(draft)
        log_id = log.id
    _audit(uid, "food_image.recognition.confirm", log_id)
    return result_log, result_draft, True


def reject_draft(uid: str, draft_id: int) -> dict[str, Any]:
    uid = _uid(uid)
    db.init_db()
    with SessionLocal() as session, session.begin():
        row = session.scalar(
            select(FoodRecognitionDraft).where(
                FoodRecognitionDraft.id == draft_id,
                FoodRecognitionDraft.user_id == uid,
            )
        )
        if row is None:
            raise NotFound()
        if row.status == "draft":
            row.status = "rejected"
            row.updated_at = now()
        result = _draft_dict(row)
    _audit(uid, "food_image.recognition.reject", draft_id)
    return result

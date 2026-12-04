"""Regression contracts for knowledge citations on fitness-generated outputs."""
from __future__ import annotations

from datetime import date
from uuid import uuid4

from app.fitness import knowledge_service
from app.fitness.nutrition_schemas import MealPlanGenerateRequest
from app.fitness.nutrition_service import generate_plan as generate_recipe
from app.fitness.review import generate_weekly_review
from app.fitness.workout_schemas import WorkoutPlanGenerateRequest
from app.fitness.workout_service import generate_plan as generate_workout


def test_generated_fitness_outputs_keep_facts_separate_from_plan_content(monkeypatch, uid):
    """Knowledge retrieval is best effort and is returned as additive metadata."""
    facts = [
        {
            "chunk_id": 17,
            "relevance": 0.91,
            "snippet": "疼痛时停止训练。",
            "citation": "安全提示 · public.md · v1 · 片段 1",
            "source": {"title": "安全提示", "version": 1},
        }
    ]
    monkeypatch.setattr(knowledge_service, "citations_for", lambda *_args, **_kwargs: facts)

    review = generate_weekly_review(uid, date(2026, 11, 9), date(2026, 11, 15))
    assert review["knowledge_facts"] == facts
    assert review["citations"] == facts

    workout = generate_workout(
        uid,
        WorkoutPlanGenerateRequest(idempotency_key=f"kb-workout-{uuid4().hex}"),
    )
    assert workout["knowledge_facts"] == facts
    assert workout["citations"] == facts
    assert workout["plan"]["training_days"]

    recipe = generate_recipe(
        uid,
        MealPlanGenerateRequest(
            plan_date=date(2026, 11, 15),
            idempotency_key=f"kb-recipe-{uuid4().hex}",
        ),
    )
    assert recipe["knowledge_facts"] == facts
    assert recipe["citations"] == facts
    assert recipe["meals"]


def test_safety_response_adds_references_without_exposing_request(monkeypatch, uid):
    from app.agent.fitness_chat import respond

    facts = [
        {
            "chunk_id": 23,
            "relevance": 1.0,
            "snippet": "出现明显不适时应停止并寻求专业帮助。",
            "citation": "运动安全 · safety.md · v2 · 片段 1",
            "source": {"title": "运动安全", "version": 2},
        }
    ]
    monkeypatch.setattr(knowledge_service, "citations_for", lambda *_args, **_kwargs: facts)
    secret_health_detail = "我的胸痛和病历编号 123456"
    result = respond(uid, "fitness.workout.plan.generate", secret_health_detail)

    safety = result["safety"]
    assert safety["blocked"] is True
    assert safety["knowledge_facts"] == facts
    assert safety["citations"] == facts
    # The safety payload contains category and guidance only; raw request text
    # and health identifiers never enter the returned result.
    assert secret_health_detail not in str(result)


def test_recipe_api_keeps_knowledge_metadata(monkeypatch, client, auth):
    facts = [{"chunk_id": 31, "relevance": 0.8, "snippet": "每餐安排蛋白质。", "citation": "饮食原则 · v1"}]
    monkeypatch.setattr(knowledge_service, "citations_for", lambda *_args, **_kwargs: facts)
    response = client.post(
        "/api/fitness/recipes/generate",
        json={"date": "2026-11-16", "idempotency_key": f"kb-api-{uuid4().hex}"},
        headers=auth(f"kb-api-user-{uuid4().hex}"),
    )
    assert response.status_code in (200, 201), response.text
    data = response.json()["data"]
    assert data["knowledge_facts"] == facts
    assert data["citations"] == facts


def test_graph_safety_state_exposes_citations(monkeypatch, uid):
    from app.agent.subgraphs import chat

    facts = [{"chunk_id": 41, "relevance": 1.0, "snippet": "出现严重不适时停止。", "citation": "安全提示 · v1"}]
    monkeypatch.setattr(knowledge_service, "citations_for", lambda *_args, **_kwargs: facts)
    result = chat.node_chat({"user_id": uid, "thread_id": "kb-safety", "message": "我胸痛，帮我安排训练"})
    assert result["fitness_safety"]["blocked"] is True
    assert result["knowledge_facts"] == facts
    assert result["citations"] == facts

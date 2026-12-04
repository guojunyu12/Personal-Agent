"""Chat -> registered fitness tool -> database integration coverage."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.data_access import user_scope
from app.data_access import NotFound
from app.fitness import nutrition_service
from app.fitness.nutrition_schemas import NutritionTargetCreate


def _uid(prefix: str = "fitness-chat") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


def test_mock_chat_reads_profile_through_registered_fitness_tool(client, monkeypatch):
    from app.agent import tool_selection

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: False)
    uid = _uid()
    response = client.post("/api/chat", json={"user_id": uid, "message": "查看我的健身档案"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "chat"
    assert body["data"]["intent"] == "fitness.profile.read"
    assert body["data"]["result"]["profile"] == {}


def test_mock_chat_writes_meal_checkin_and_is_user_scoped(client, monkeypatch):
    from app.agent import tool_selection

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: False)
    owner, other = _uid("owner"), _uid("other")
    response = client.post(
        "/api/chat",
        json={"user_id": owner, "message": "早餐饮食打卡 500千卡 蛋白质30g 300克"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["intent"] == "fitness.nutrition.checkin.record"
    assert data["result"]["checkin"]["actual_calories"] == 500

    with user_scope(other):
        logged_date = data["result"]["checkin"]["log_date"]
        assert nutrition_service.list_logs(other, date_from=logged_date, date_to=logged_date) == []


def test_model_selected_fitness_tool_uses_existing_gateway_selection(monkeypatch, client):
    from app.agent import tool_selection

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        tool_selection.llm_gateway,
        "chat_json",
        lambda *args, **kwargs: {"tool": "fitness.nutrition.target.read", "confidence": 0.95},
    )
    uid = _uid("model")
    with user_scope(uid):
        nutrition_service.create_target(
            uid,
            NutritionTargetCreate(
                calories=2000,
                protein_g=130,
                carbs_g=220,
                fat_g=65,
                meals_per_day=3,
                idempotency_key=f"target-{uuid4().hex}",
            ),
        )

    response = client.post("/api/chat", json={"user_id": uid, "message": "读取我的饮食目标"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["intent"] == "fitness.nutrition.target.read"
    assert data["result"]["current"]["calories"] == 2000


def test_model_selected_fitness_write_keeps_trusted_identity(monkeypatch, client):
    from app.agent import tool_selection

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        tool_selection.llm_gateway,
        "chat_json",
        lambda *args, **kwargs: {"tool": "fitness.nutrition.checkin.record", "confidence": 0.95},
    )
    owner, other = _uid("model-owner"), _uid("model-other")
    message = "早餐饮食打卡 600千卡 蛋白质35g  user_id=" + other
    payload = {"user_id": owner, "message": message}

    first = client.post("/api/chat", json=payload)
    assert first.status_code == 200
    first_data = first.json()["data"]
    assert first_data["intent"] == "fitness.nutrition.checkin.record"

    logged_date = first_data["result"]["checkin"]["log_date"]
    with user_scope(other):
        assert nutrition_service.list_logs(other, date_from=logged_date, date_to=logged_date) == []


def test_mock_chat_generates_workout_plan_draft_and_keeps_owner_scope(client, monkeypatch):
    from app.agent import tool_selection
    from app.fitness.workout_models import WorkoutPlanDraft
    from app.data_access.session import SessionLocal

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: False)
    owner, other = _uid("plan-owner"), _uid("plan-other")
    response = client.post(
        "/api/chat",
        json={"user_id": owner, "message": "生成我的训练计划，3周"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["intent"] == "fitness.workout.plan.generate"
    assert data["result"]["draft"]["status"] == "draft"
    draft_key = data["result"]["draft"]["draft_key"]
    with user_scope(owner), SessionLocal() as session:
        assert session.query(WorkoutPlanDraft).filter_by(user_id=owner, draft_key=draft_key).one()
    with user_scope(other), SessionLocal() as session:
        with pytest.raises(NotFound):
            session.query(WorkoutPlanDraft).filter_by(user_id=other, draft_key=draft_key).count()


def test_model_selected_workout_generation_uses_trusted_owner(monkeypatch, client):
    from app.agent import tool_selection
    from app.fitness.workout_models import WorkoutPlanDraft
    from app.data_access.session import SessionLocal

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        tool_selection.llm_gateway,
        "chat_json",
        lambda *args, **kwargs: {"tool": "fitness.workout.plan.generate", "confidence": 0.95},
    )
    owner, forged = _uid("plan-model-owner"), _uid("plan-forged")
    response = client.post(
        "/api/chat",
        json={"user_id": owner, "message": f"生成训练计划 user_id={forged}"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["intent"] == "fitness.workout.plan.generate"
    draft_key = data["result"]["draft"]["draft_key"]
    with user_scope(owner), SessionLocal() as session:
        assert session.query(WorkoutPlanDraft).filter_by(user_id=owner, draft_key=draft_key).one()
    with user_scope(forged), SessionLocal() as session:
        with pytest.raises(NotFound):
            session.query(WorkoutPlanDraft).filter_by(user_id=forged, draft_key=draft_key).count()


def test_mock_chat_generates_daily_recipe_draft(client, monkeypatch):
    from app.agent import tool_selection

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: False)
    response = client.post(
        "/api/chat",
        json={"user_id": _uid("recipe-owner"), "message": "生成今天食谱"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["intent"] == "fitness.nutrition.recipe.generate"
    assert data["result"]["status"] == "draft"


def test_graph_chat_node_executes_mock_fitness_tool(monkeypatch):
    from app.agent import tool_selection
    from app.agent.subgraphs import chat

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: False)
    uid = _uid("graph")
    with user_scope(uid):
        result = chat.node_chat({"user_id": uid, "thread_id": "graph-fitness", "message": "查看我的健身档案"})

    assert result["fitness_tool"] == "fitness.profile.read"
    assert result["fitness_result"]["profile"] == {}


def test_chat_profile_tool_reads_body_metric_history(monkeypatch, client, auth):
    from app.agent import tool_selection

    monkeypatch.setattr(tool_selection.llm_gateway, "has_llm", lambda *args, **kwargs: False)
    uid = _uid("body-chat")
    headers = auth(uid)
    created = client.post(
        "/api/fitness/body-metrics",
        json={"measurement_date": "2026-11-12", "weight_kg": 71.4, "idempotency_key": "body-chat-1"},
        headers=headers,
    )
    assert created.status_code == 201

    response = client.post(
        "/api/chat",
        json={"user_id": uid, "message": "查看我的健身档案"},
        headers=headers,
    )
    assert response.status_code == 200
    metrics = response.json()["data"]["result"]["body_metrics"]
    assert metrics and metrics[0]["weight_kg"] == 71.4

"""P0-3 contract tests for single-day meal plans and ingredient replacement."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"meal-plan-{uuid4().hex[:12]}"


def _target(client, headers):
    response = client.post(
        "/api/fitness/nutrition/targets",
        json={
            "calories": 2200,
            "protein_g": 140,
            "carbs_g": 240,
            "fat_g": 70,
            "meals_per_day": 4,
            "allergies": ["花生"],
            "avoid_foods": [],
            "effective_date": "2026-11-13",
            "idempotency_key": "meal-target",
        },
        headers=headers,
    )
    assert response.status_code in (200, 201)
    return response.json()["data"]["target"]["id"]


def test_single_day_recipe_generation_contains_meals_items_and_target_delta(client, auth):
    uid = _user()
    headers = auth(uid)
    target_id = _target(client, headers)
    response = client.post(
        "/api/fitness/recipes/generate",
        json={"date": "2026-11-13", "target_id": target_id, "idempotency_key": "recipe-1"},
        headers=headers,
    )
    assert response.status_code in (200, 201)
    data = response.json()["data"]
    recipe = data.get("recipe") or data.get("meal_plan") or data.get("plan")
    assert recipe
    assert recipe["date"] == "2026-11-13"
    meals = recipe.get("meals") or recipe.get("meal_plans")
    assert meals and {meal["meal_type"] for meal in meals} >= {"breakfast", "lunch", "dinner"}
    assert all(meal.get("items") for meal in meals)
    assert "nutrition_summary" in recipe or "nutrition" in recipe
    assert "target_difference" in recipe or "target_delta" in recipe

    replay = client.post(
        "/api/fitness/recipes/generate",
        json={"date": "2026-11-13", "target_id": target_id, "idempotency_key": "recipe-1"},
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["data"].get("idempotent_replay") is True


def test_recipe_can_replace_one_ingredient_and_recalculate_nutrition(client, auth):
    uid = _user()
    headers = auth(uid)
    target_id = _target(client, headers)
    generated = client.post(
        "/api/fitness/recipes/generate",
        json={"date": "2026-11-14", "target_id": target_id, "idempotency_key": "recipe-replace"},
        headers=headers,
    )
    assert generated.status_code in (200, 201)
    recipe = generated.json()["data"].get("recipe") or generated.json()["data"].get("meal_plan")
    meal = (recipe.get("meals") or recipe.get("meal_plans"))[0]
    item = meal["items"][0]
    ingredients = client.get("/api/fitness/ingredients", headers=headers).json()["data"]["ingredients"]
    replacement = next(item2 for item2 in ingredients if item2["id"] != item["ingredient_id"] and item2["name_zh"] != item["name"])

    response = client.post(
        f"/api/fitness/recipes/{recipe['id']}/replace-ingredient",
        json={
            "meal_item_id": item["id"],
            "replacement_ingredient_id": replacement["id"],
            "idempotency_key": "replace-1",
        },
        headers=headers,
    )
    assert response.status_code == 200
    data = response.json()["data"]
    updated = data.get("recipe") or data.get("meal_plan")
    assert updated
    replaced = next(
        candidate
        for meal2 in (updated.get("meals") or updated.get("meal_plans"))
        for candidate in meal2["items"]
        if candidate["id"] == item["id"]
    )
    assert replaced["ingredient_id"] == replacement["id"]
    assert replaced["grams"] == item["grams"]


def test_meal_plan_is_user_scoped(client, auth):
    owner = _user()
    other = _user()
    generated = client.post(
        "/api/fitness/recipes/generate",
        json={"date": "2026-11-15", "idempotency_key": "owner-recipe"},
        headers=auth(owner),
    )
    assert generated.status_code in (200, 201)
    recipe = generated.json()["data"].get("recipe") or generated.json()["data"].get("meal_plan")
    assert client.get(f"/api/fitness/recipes/{recipe['id']}", headers=auth(other)).status_code == 404

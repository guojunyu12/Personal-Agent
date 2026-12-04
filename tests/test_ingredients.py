"""P0-3 contract tests for the shared ingredient library."""

from __future__ import annotations

from uuid import uuid4


def _user() -> str:
    return f"ingredients-{uuid4().hex[:12]}"


def test_ingredients_list_has_nutrition_and_substitution_fields(client, auth):
    response = client.get("/api/fitness/ingredients", headers=auth(_user()))
    assert response.status_code == 200
    ingredients = response.json()["data"]["ingredients"]
    assert ingredients
    required = {
        "id",
        "name_zh",
        "category",
        "calories_per_100g",
        "protein_per_100g",
        "carbs_per_100g",
        "fat_per_100g",
        "unit",
        "allergens",
        "substitutes",
    }
    assert required <= ingredients[0].keys()


def test_ingredients_support_search_category_and_allergen_filters(client, auth):
    headers = auth(_user())
    response = client.get("/api/fitness/ingredients", params={"q": "鸡", "category": "protein"}, headers=headers)
    assert response.status_code == 200
    ingredients = response.json()["data"]["ingredients"]
    assert ingredients
    assert all("鸡" in item["name_zh"] or "鸡" in " ".join(item.get("aliases", [])) for item in ingredients)
    assert all(item["category"] == "protein" for item in ingredients)

    allergen = client.get("/api/fitness/ingredients", params={"allergen": "花生"}, headers=headers)
    assert allergen.status_code == 200
    assert all("花生" in item.get("allergens", []) for item in allergen.json()["data"]["ingredients"])


def test_ingredient_detail_returns_seeded_record_and_missing_is_404(client, auth):
    headers = auth(_user())
    listed = client.get("/api/fitness/ingredients", headers=headers).json()["data"]["ingredients"]
    ingredient_id = listed[0]["id"]
    detail = client.get(f"/api/fitness/ingredients/{ingredient_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["ingredient"]["id"] == ingredient_id
    assert client.get("/api/fitness/ingredients/999999", headers=headers).status_code == 404

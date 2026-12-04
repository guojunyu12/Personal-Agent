from __future__ import annotations

from uuid import uuid4


def _user(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


def test_weekly_review_api_is_authenticated_scoped_and_date_bounded(client, auth):
    owner, other = _user("review-owner"), _user("review-other")
    owner_headers, other_headers = auth(owner), auth(other)

    assert client.get("/api/fitness/weekly-review", headers=owner_headers).status_code == 200
    body = client.get(
        "/api/fitness/weekly-review?start_date=2026-11-09&end_date=2026-11-15",
        headers=owner_headers,
    )
    assert body.status_code == 200
    review = body.json()["data"]["review"]
    assert review["period"] == {"start_date": "2026-11-09", "end_date": "2026-11-15"}
    assert review["body_metrics"]["history_available"] is False
    assert "医疗诊断" in review["disclaimer"]

    other_review = client.get(
        "/api/fitness/weekly-review?start_date=2026-11-09&end_date=2026-11-15",
        headers=other_headers,
    )
    assert other_review.status_code == 200
    assert other_review.json()["data"]["review"]["training"]["sessions"] == 0


def test_weekly_review_api_rejects_invalid_period(client, auth):
    response = client.get(
        "/api/fitness/weekly-review?start_date=2026-11-10&end_date=2026-11-09",
        headers=auth(_user("review-invalid")),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_review_period"

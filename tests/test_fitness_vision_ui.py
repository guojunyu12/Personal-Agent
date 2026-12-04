"""Static regression contracts for the food-photo check-in flow.

The browser workspace intentionally keeps the photo as an opaque reference and
requires an explicit confirmation before creating a meal log.  These tests
protect those user-facing safety boundaries without needing a real browser or
vision provider.
"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _source() -> tuple[str, str, str]:
    return (
        (ROOT / "static/fitness.html").read_text(encoding="utf-8"),
        (ROOT / "static/js/fitness.js").read_text(encoding="utf-8"),
        (ROOT / "static/js/api.js").read_text(encoding="utf-8"),
    )


def test_food_photo_flow_has_upload_recognize_and_explicit_confirmation():
    html, js, api = _source()
    assert 'type="file"' in js
    assert "accept=\"image/jpeg,image/png,image/webp\"" in js
    for marker in (
        "createFoodImage",
        "recognizeFoodImage",
        "confirmFoodRecognitionDraft",
        "data-draft-row",
        "确认食材并写入饮食打卡",
    ):
        assert marker in js
    assert "/api/fitness/food-images" in api
    assert "/api/fitness/food-recognition-drafts" in api
    assert "window.prompt" not in js
    assert "API_KEY" not in js and "api_key" not in js.lower()


def test_food_photo_keeps_only_hash_reference_and_structured_nutrition():
    _html, js, _api = _source()
    assert "fileSha256" in js
    assert "sha256" in js
    assert "client-upload:" in js
    assert "营养值以食材库为准" in js
    assert "识别结果不会直接写入打卡" in js
    assert "食材库重新计算营养汇总" in js


def test_food_photo_has_mobile_error_empty_and_fallback_copy():
    _html, js, _api = _source()
    css = (ROOT / "static/fitness.css").read_text(encoding="utf-8")
    for marker in ("图片识别没有完成", "没有识别到可确认的食材", "换一张更清晰", "手动记录"):
        assert marker in js
    assert "food-draft" in css
    assert "food-image-picker" in css
    assert "@media (max-width:380px)" in css

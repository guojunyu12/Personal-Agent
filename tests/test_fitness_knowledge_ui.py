"""UI contracts for knowledge-base citations in the fitness workspace."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_fitness_pages_render_source_version_updated_at_and_reference_disclaimer():
    js = (ROOT / "static/js/fitness.js").read_text(encoding="utf-8")
    css = (ROOT / "static/fitness.css").read_text(encoding="utf-8")
    for marker in (
        "citationMarkup",
        "知识库参考",
        "训练建议参考",
        "食谱说明参考",
        "仅供参考",
        "source_name",
        "updated_at",
        "version",
        "knowledge-search-form",
        "knowledgeSearch",
    ):
        assert marker in js
    assert "knowledge-citations" in css
    assert "window.prompt" not in js


def test_api_exposes_user_scoped_knowledge_search_wrapper():
    api = (ROOT / "static/js/api.js").read_text(encoding="utf-8")
    assert "knowledgeSearch" in api
    assert "/api/fitness/knowledge/search" in api
    assert "knowledge_base" in api
    assert "top_k" in api
    assert "threshold" in api

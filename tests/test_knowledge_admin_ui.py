from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_admin_knowledge_page_has_import_rebuild_and_status_flow():
    script = (ROOT / "static/admin/admin.js").read_text(encoding="utf-8")
    for marker in (
        "knowledge: '健身知识库'",
        "fitness-knowledge/documents",
        "fitness-knowledge/index-status",
        "导入公共知识文档",
        "导入并建立索引",
        "重建索引",
        "Embedding",
        "visibility:'public'",
    ):
        assert marker in script


def test_admin_knowledge_page_does_not_display_document_body_in_table():
    script = (ROOT / "static/admin/admin.js").read_text(encoding="utf-8")
    assert "doc.content ||" not in script
    assert "doc.content;" not in script
    assert "API Key" not in script[script.find("async function knowledge") :]

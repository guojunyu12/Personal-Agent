"""Schemas for fitness/nutrition knowledge import and retrieval."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class KnowledgeDocumentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_id: str = ""
    title: str = Field(min_length=1, max_length=256)
    source_name: str = Field(min_length=1, max_length=256)
    source_uri: str = Field(default="", max_length=512)
    knowledge_base: str = Field(default="fitness", min_length=1, max_length=64)
    source_type: Literal["markdown", "json", "text"] = "markdown"
    content: str = Field(min_length=1, max_length=2_000_000)
    visibility: Literal["public", "private"] = "private"
    updated_at_source: datetime | None = None
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator("title", "source_name", "source_uri", "knowledge_base", mode="before")
    @classmethod
    def clean_text(cls, value):
        value = str(value or "").strip()
        if "\x00" in value:
            raise ValueError("文本不能包含控制字符")
        return value


class KnowledgeSearchQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str = Field(min_length=1, max_length=1000)
    knowledge_base: str | None = Field(default=None, max_length=64)
    mode: Literal["keyword", "semantic", "hybrid"] = "hybrid"
    top_k: int = Field(default=5, ge=1, le=50)
    threshold: float = Field(default=0.0, ge=0.0, le=1.0)


class KnowledgeSearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_id: int
    relevance: float
    snippet: str
    citation: str
    source: dict
    embedding_status: str

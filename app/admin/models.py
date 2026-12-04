"""User access flags and hash-only admin change journal."""
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def now():
    return datetime.now(timezone.utc)


class AdminChangeLog(Base):
    __tablename__ = "admin_change_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(128))
    before_hash: Mapped[str] = mapped_column(String(64))
    after_hash: Mapped[str] = mapped_column(String(64))
    principal: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AdminUserFlag(Base):
    __tablename__ = "admin_user_flags"
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ModelProviderConfig(Base):
    """Operator-managed model endpoint metadata.

    Secrets are never stored here. ``api_key_env`` and ``credential_ref`` are
    references resolved at connection-test or runtime, and are never returned
    as credential values by the admin API.
    """

    __tablename__ = "model_provider_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_name: Mapped[str] = mapped_column(String(128), index=True)
    base_url: Mapped[str] = mapped_column(String(512))
    model_name: Mapped[str] = mapped_column(String(256))
    api_key_env: Mapped[str] = mapped_column(String(128), default="")
    credential_ref: Mapped[str] = mapped_column(String(256), default="")
    embedding_model: Mapped[str] = mapped_column(String(256), default="")
    vision_model: Mapped[str] = mapped_column(String(256), default="")
    timeout_seconds: Mapped[float] = mapped_column(default=60.0)
    capabilities_json: Mapped[str] = mapped_column(Text, default="[]")
    default_roles_json: Mapped[str] = mapped_column(Text, default="[]")
    notes: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    source: Mapped[str] = mapped_column(String(32), default="operator")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


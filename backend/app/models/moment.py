import uuid
from sqlalchemy import Column, String, Text, DateTime, Float, JSON, ForeignKey, Index, Boolean
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import func

from app.database import Base


class Moment(Base):
    __tablename__ = "moments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    content = Column(Text, nullable=False)
    mood = Column(String(50), nullable=True)
    mood_score = Column(Float, default=0.5)
    source_type = Column(String(50), default="manual")
    source_id = Column(String(255), nullable=True)
    visibility = Column(String(30), default="private")
    scope = Column(String(30), default="daily")
    project_id = Column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    meta = Column(JSON, default=dict)
    sources_used = Column(JSONB, default=list)
    archived = Column(Boolean, default=False)
    archived_at = Column(DateTime(timezone=True), nullable=True)
    archive_reason = Column(String(80), nullable=True)
    locked = Column(Boolean, default=False)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    assistant_liked_at = Column(DateTime(timezone=True), nullable=True)
    user_liked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    embedding = Column(Vector(1024), nullable=True)
    embedding_model = Column(String(100), nullable=True)

    __table_args__ = (
        Index("ix_moments_source_type", "source_type"),
        Index("ix_moments_visibility", "visibility"),
        Index("ix_moments_scope", "scope"),
        Index("ix_moments_project_id", "project_id"),
        Index("ix_moments_archived", "archived"),
        Index("ix_moments_locked", "locked"),
        Index("ix_moments_created_at", "created_at"),
    )


class MomentComment(Base):
    __tablename__ = "moment_comments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    moment_id = Column(UUID(as_uuid=True), ForeignKey("moments.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(30), default="assistant")
    author = Column(String(100), nullable=True)
    content = Column(Text, nullable=False)
    meta = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_moment_comments_moment_id", "moment_id"),
        Index("ix_moment_comments_created_at", "created_at"),
    )

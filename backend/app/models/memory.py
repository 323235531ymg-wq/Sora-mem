from sqlalchemy import Column, String, Text, DateTime, Float, JSON, Boolean, Index, Integer
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from pgvector.sqlalchemy import Vector
import uuid
from app.database import Base

class Memory(Base):
    __tablename__ = "memories"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    content = Column(Text, nullable=False)
    summary = Column(Text, nullable=True)
    embedding = Column(Vector(1024), nullable=True)
    embedding_model = Column(String(100), nullable=True)  # 生成该向量的嵌入模型；换模型后由后台任务逐步重嵌入
    heat = Column(Float, default=1.0)           # 热度，衰减用
    mood_score = Column(Float, default=0.5)     # 情绪分数：0=低落，1=积极
    locked = Column(Boolean, default=False)     # 手动锁定，锁定后不参与整合衰减
    archived = Column(Boolean, default=False)
    archived_at = Column(DateTime(timezone=True), nullable=True)
    archive_reason = Column(String(80), nullable=True)
    source = Column(String(50), default="chat")  # chat/diary/reading/writing/moment/manual
    source_id = Column(String(255), nullable=True)
    valence = Column(Float, default=0.5)
    arousal = Column(Float, default=0.3)
    activation_count = Column(Integer, default=0)
    last_active = Column(DateTime(timezone=True), nullable=True)
    category = Column(String(50), nullable=True)
    tags = Column(JSON, default=list)
    project_id = Column(UUID(as_uuid=True), nullable=True)   # NULL=日常记忆
    source_conversation_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    content_updated_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_memories_project_id", "project_id"),
        Index("ix_memories_heat", "heat"),
        Index("ix_memories_locked", "locked"),
        Index("ix_memories_archived", "archived"),
        Index("ix_memories_source", "source"),
        Index("ix_memories_last_active", "last_active"),
    )

from sqlalchemy import Column, String, Text, DateTime, Float, JSON, Boolean, Integer, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from pgvector.sqlalchemy import Vector
import uuid
from app.database import Base

class Diary(Base):
    __tablename__ = "diary"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(255), nullable=True)
    content = Column(Text, nullable=False)
    entry_type = Column(String(20), default="daily") # daily/weekly/monthly/yearly
    period_start = Column(DateTime(timezone=True), nullable=True)
    period_end = Column(DateTime(timezone=True), nullable=True)
    mood = Column(String(50), nullable=True)        # 心情标签
    mood_score = Column(Float, nullable=True)       # 情绪分数 0~1
    locked = Column(Boolean, default=False)         # 锁定后不删除、不参与整合
    embedding = Column(Vector(1024), nullable=True)
    embedding_model = Column(String(100), nullable=True)
    tags = Column(JSON, default=list)
    date = Column(DateTime(timezone=True), nullable=True)   # 日记日期（可与创建时间不同）
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class DiaryGenerationTask(Base):
    __tablename__ = "diary_generation_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    client_key = Column(String(255), nullable=False)
    entry_type = Column(String(20), nullable=False)
    offset = Column(Integer, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="pending")
    entry = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_diary_generation_tasks_client_key", "client_key"),
        Index("ix_diary_generation_tasks_status", "status"),
        Index("ix_diary_generation_tasks_created_at", "created_at"),
    )

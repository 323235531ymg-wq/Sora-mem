import uuid
from sqlalchemy import Column, String, Text, DateTime, ForeignKey, Integer, Float, JSON, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
from pgvector.sqlalchemy import Vector

from app.database import Base


class Book(Base):
    __tablename__ = "books"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String(500), nullable=False)
    author = Column(String(255), nullable=True)
    format = Column(String(20), nullable=False)              # txt | epub
    source_filename = Column(String(500), nullable=True)
    total_chapters = Column(Integer, default=0)
    current_chapter = Column(Integer, default=0)             # 阅读进度：已读到第几章（0-based）
    max_progress = Column(Float, nullable=False, default=0.0)  # 全书阅读最深进度 0.0~1.0，只增不减
    tags = Column(JSON, default=list)                        # 书标签，便于分类
    meta = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_books_created_at", "created_at"),
    )


class BookChapter(Base):
    __tablename__ = "book_chapters"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    book_id = Column(UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False)
    chapter_index = Column(Integer, nullable=False)          # 0-based 章序
    title = Column(String(500), nullable=True)
    content = Column(Text, nullable=False)
    char_count = Column(Integer, default=0)
    preread_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_book_chapters_book_id", "book_id"),
        UniqueConstraint("book_id", "chapter_index", name="uq_book_chapters_book_chapter"),
    )


class Annotation(Base):
    __tablename__ = "annotations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    book_id = Column(UUID(as_uuid=True), ForeignKey("books.id", ondelete="CASCADE"), nullable=False)
    chapter_index = Column(Integer, nullable=False)
    anchor_text = Column(Text, nullable=False)               # 选中的原文
    start_offset = Column(Integer, nullable=True)            # 章内字符偏移，供阅读器高亮定位
    end_offset = Column(Integer, nullable=True)
    note = Column(Text, nullable=True)                       # 批注（AI 或用户）
    source = Column(String(20), default="ai")               # user | ai
    embedding = Column(Vector(1024), nullable=True)
    embedding_model = Column(String(100), nullable=True)
    meta = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_annotations_book_id", "book_id"),
        Index("ix_annotations_book_chapter", "book_id", "chapter_index"),
        Index("ix_annotations_source", "source"),
    )


class AnnotationComment(Base):
    __tablename__ = "annotation_comments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    annotation_id = Column(UUID(as_uuid=True), ForeignKey("annotations.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(30), default="assistant")          # user | assistant
    author = Column(String(100), nullable=True)
    content = Column(Text, nullable=False)
    meta = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_annotation_comments_annotation_id", "annotation_id"),
        Index("ix_annotation_comments_created_at", "created_at"),
    )

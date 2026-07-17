from sqlalchemy import Column, String, Text, DateTime, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func
import uuid

from app.database import Base


class DraftAttachment(Base):
    __tablename__ = "draft_attachments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    draft_session_id = Column(UUID(as_uuid=True), nullable=False)
    filename = Column(String(255), nullable=False)
    file_type = Column(String(50), nullable=True)
    content_text = Column(Text, nullable=False)
    image_path = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_draft_attachments_draft_session_id", "draft_session_id"),
    )

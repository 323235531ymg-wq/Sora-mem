from sqlalchemy import Column, Date, DateTime, Float, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func
import uuid

from app.database import Base


class DailySignal(Base):
    __tablename__ = "daily_signals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    signal_date = Column(Date, nullable=False, unique=True, index=True)

    screen_time_minutes = Column(Integer, nullable=True)
    app_usage = Column(JSONB, nullable=False, default=list)
    pickup_count = Column(Integer, nullable=True)
    sleep_minutes = Column(Integer, nullable=True)
    step_count = Column(Integer, nullable=True)
    active_minutes = Column(Integer, nullable=True)
    resting_heart_rate = Column(Float, nullable=True)

    weather = Column(JSONB, nullable=False, default=dict)
    clothing_guide = Column(Text, nullable=True)
    weather_updated_at = Column(DateTime(timezone=True), nullable=True)
    clothing_guide_generated_at = Column(DateTime(timezone=True), nullable=True)
    collected_at = Column(DateTime(timezone=True), nullable=True)
    device_timezone = Column(String(64), nullable=True)
    raw_payload = Column(JSON, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("signal_date", name="uq_daily_signals_signal_date"),
    )

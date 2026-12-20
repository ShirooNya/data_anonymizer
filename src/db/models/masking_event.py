import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base


class MaskingEvent(Base):
    __tablename__ = "masking_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    request_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    operation_type: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    batch_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    total_entities: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    # Храним только агрегированные счётчики по типам сущностей (Zero PII)
    entity_counts: Mapped[dict[str, int]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    cache_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    rules_source: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    rules_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    processing_time_ms: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        index=True,
    )

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base
from src.engine.patterns import EntityType, MaskingStrategy, ValidatorType


class MaskingRule(Base):
    __tablename__ = "masking_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False, unique=True)
    # native_enum=False хранит значения как VARCHAR — расширение Enum не потребует ALTER TYPE
    entity_type: Mapped[EntityType] = mapped_column(
        Enum(EntityType, name="entity_type_enum", native_enum=False),
        nullable=False,
        index=True,
    )
    pattern: Mapped[str] = mapped_column(Text, nullable=False)
    validator_type: Mapped[ValidatorType] = mapped_column(
        Enum(ValidatorType, name="validator_type_enum", native_enum=False),
        nullable=False,
        default=ValidatorType.NONE,
    )
    strategy: Mapped[MaskingStrategy] = mapped_column(
        Enum(MaskingStrategy, name="masking_strategy_enum", native_enum=False),
        nullable=False,
        default=MaskingStrategy.PARTIAL,
    )
    mask_char: Mapped[str] = mapped_column(
        String(1),
        nullable=False,
        default="*",
        server_default="*",
    )
    priority: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.engine.patterns import EntityType, MaskingStrategy, ValidatorType


def _validate_regex(value: str) -> str:
    try:
        re.compile(value)
    except re.error as exc:
        raise ValueError(f"Invalid regular expression: {exc}") from exc
    return value


class RuleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    entity_type: EntityType
    pattern: str = Field(..., min_length=1)
    validator_type: ValidatorType = ValidatorType.NONE
    strategy: MaskingStrategy = MaskingStrategy.PARTIAL
    mask_char: str = Field(default="*", min_length=1, max_length=1)
    priority: int = Field(default=0, ge=0, le=1000)
    is_active: bool = True

    @field_validator("pattern")
    @classmethod
    def check_pattern(cls, v: str) -> str:
        return _validate_regex(v)


class RuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    entity_type: EntityType | None = None
    pattern: str | None = Field(default=None, min_length=1)
    validator_type: ValidatorType | None = None
    strategy: MaskingStrategy | None = None
    mask_char: str | None = Field(default=None, min_length=1, max_length=1)
    priority: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None

    @field_validator("pattern")
    @classmethod
    def check_pattern(cls, v: str | None) -> str | None:
        return _validate_regex(v) if v is not None else None


class RuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    entity_type: EntityType
    pattern: str
    validator_type: ValidatorType
    strategy: MaskingStrategy
    mask_char: str
    priority: int
    is_active: bool
    created_at: datetime
    updated_at: datetime
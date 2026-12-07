import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.engine.patterns import EntityType, MaskingStrategy, ValidatorType
from src.engine.regex_safety import MAX_PATTERN_LENGTH, compile_safe_regex
from src.schemas.mask import MaskedEntitySchema, TextItem


def _validate_pattern(value: str) -> str:
    compile_safe_regex(value)
    return value


class RuleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    entity_type: EntityType
    pattern: str = Field(..., min_length=1, max_length=MAX_PATTERN_LENGTH)
    validator_type: ValidatorType = ValidatorType.NONE
    strategy: MaskingStrategy = MaskingStrategy.PARTIAL
    mask_char: str = Field(default="*", min_length=1, max_length=1)
    priority: int = Field(default=0, ge=0, le=1000)
    is_active: bool = True

    @field_validator("pattern")
    @classmethod
    def check_pattern(cls, v: str) -> str:
        return _validate_pattern(v)


class RuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    entity_type: EntityType | None = None
    pattern: str | None = Field(default=None, min_length=1, max_length=MAX_PATTERN_LENGTH)
    validator_type: ValidatorType | None = None
    strategy: MaskingStrategy | None = None
    mask_char: str | None = Field(default=None, min_length=1, max_length=1)
    priority: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None

    @field_validator("pattern")
    @classmethod
    def check_pattern(cls, v: str | None) -> str | None:
        return _validate_pattern(v) if v is not None else None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "RuleUpdate":
        null_fields = [
            field for field in self.model_fields_set if getattr(self, field) is None
        ]
        if null_fields:
            raise ValueError(f"Fields cannot be null: {', '.join(sorted(null_fields))}")
        return self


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


class RuleDryRunRequest(BaseModel):
    entity_type: EntityType = EntityType.CUSTOM
    pattern: str = Field(..., min_length=1, max_length=MAX_PATTERN_LENGTH)
    validator_type: ValidatorType = ValidatorType.NONE
    strategy: MaskingStrategy = MaskingStrategy.PARTIAL
    mask_char: str = Field(default="*", min_length=1, max_length=1)
    sample_text: TextItem

    @field_validator("pattern")
    @classmethod
    def check_pattern(cls, v: str) -> str:
        return _validate_pattern(v)


class RuleDryRunResponse(BaseModel):
    masked_text: str
    detected_entities_count: int
    entities: list[MaskedEntitySchema]
    processing_time_ms: float

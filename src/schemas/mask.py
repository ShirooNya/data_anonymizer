from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from src.engine.patterns import EntityType, MaskingStrategy

TextItem = Annotated[str, StringConstraints(min_length=1, max_length=10000)]


class MaskedEntitySchema(BaseModel):
    type: EntityType
    start_index: int
    end_index: int
    replacement: str


class MaskRequest(BaseModel):
    text: TextItem = Field(
        ...,
        examples=[
            "Клиент Иван Иванов, тел +7 (999) 123-45-67, почта artem@gmail.com"
        ],
    )
    strategy: MaskingStrategy = Field(default=MaskingStrategy.PARTIAL)
    mask_char: str = Field(default="*", min_length=1, max_length=1)
    return_metadata: bool = Field(default=True)


class MaskResponse(BaseModel):
    masked_text: str
    detected_entities_count: int
    entities: list[MaskedEntitySchema] | None = None
    processing_time_ms: float


class BatchMaskRequest(BaseModel):
    texts: list[TextItem] = Field(
        ...,
        min_length=1,
        max_length=100,
        examples=[
            [
                "Почта artem@gmail.com",
                "Тел +7 (999) 123-45-67, карта 4111-1111-1111-1111",
            ]
        ],
    )
    strategy: MaskingStrategy = Field(default=MaskingStrategy.PARTIAL)
    mask_char: str = Field(default="*", min_length=1, max_length=1)
    return_metadata: bool = Field(default=True)


class BatchMaskItemResponse(BaseModel):
    masked_text: str
    detected_entities_count: int
    entities: list[MaskedEntitySchema] | None = None


class BatchMaskResponse(BaseModel):
    results: list[BatchMaskItemResponse]
    total_detected_entities: int
    processing_time_ms: float
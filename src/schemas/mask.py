from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from src.engine.patterns import EntityType, MaskingStrategy

TextItem = Annotated[str, StringConstraints(min_length=1, max_length=10000)]


class MaskedEntitySchema(BaseModel):
    type: EntityType
    start_index: int
    end_index: int
    replacement: str
    strategy: MaskingStrategy


class MaskRequest(BaseModel):
    text: TextItem = Field(
        ...,
        examples=[
            "Клиент Иван Иванов, тел +7 (999) 123-45-67, почта artem@gmail.com"
        ],
    )
    strategy: MaskingStrategy | None = Field(
        default=None,
        description="Переопределяет стратегию маскирования для всех правил; null — используется стратегия правила.",
    )
    mask_char: str | None = Field(
        default=None,
        min_length=1,
        max_length=1,
        description="Переопределяет символ маскирования; null — используется символ правила.",
    )
    entity_types: list[EntityType] | None = Field(
        default=None,
        min_length=1,
        description="Ограничивает обработку указанными типами сущностей.",
    )
    return_metadata: bool = Field(default=True)
    use_cache: bool = Field(
        default=True,
        description="Использовать кэш ответов Redis; false принудительно обходит кэш (X-Cache: BYPASS).",
    )


class MaskResponse(BaseModel):
    masked_text: str
    detected_entities_count: int
    entities: list[MaskedEntitySchema] | None = None
    processing_time_ms: float
    cached: bool = False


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
    strategy: MaskingStrategy | None = Field(
        default=None,
        description="Переопределяет стратегию маскирования для всех правил; null — используется стратегия правила.",
    )
    mask_char: str | None = Field(
        default=None,
        min_length=1,
        max_length=1,
        description="Переопределяет символ маскирования; null — используется символ правила.",
    )
    entity_types: list[EntityType] | None = Field(
        default=None,
        min_length=1,
        description="Ограничивает обработку указанными типами сущностей.",
    )
    return_metadata: bool = Field(default=True)
    use_cache: bool = Field(
        default=True,
        description="Использовать кэш ответов Redis; false принудительно обходит кэш (X-Cache: BYPASS).",
    )


class BatchMaskItemResponse(BaseModel):
    masked_text: str
    detected_entities_count: int
    entities: list[MaskedEntitySchema] | None = None


class BatchMaskResponse(BaseModel):
    results: list[BatchMaskItemResponse]
    total_detected_entities: int
    processing_time_ms: float
    cached: bool = False

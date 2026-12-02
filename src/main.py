import time
from fastapi import FastAPI
from pydantic import BaseModel, Field

from src.engine.masker import DataMasker
from src.engine.patterns import EntityType, MaskingStrategy

app = FastAPI(
    title="Data Anonymizer API",
    version="0.2.0",
)


class MaskRequest(BaseModel):
    text: str = Field(
        ...,
        min_length=1,
        max_length=10000,
        examples=[
            "Клиент Иван Иванов, тел +7 (999) 123-45-67, почта artem@gmail.com, карта 4111-1111-1111-1111"
        ],
    )
    strategy: MaskingStrategy = Field(default=MaskingStrategy.PARTIAL)
    mask_char: str = Field(default="*", min_length=1, max_length=1)
    return_metadata: bool = Field(default=True)


class MaskedEntitySchema(BaseModel):
    type: EntityType
    start_index: int
    end_index: int
    replacement: str


class MaskResponse(BaseModel):
    masked_text: str
    detected_entities_count: int
    entities: list[MaskedEntitySchema] | None = None
    processing_time_ms: float


@app.post("/api/v1/mask/text", response_model=MaskResponse)
def mask_text_endpoint(request: MaskRequest) -> MaskResponse:
    start_time = time.perf_counter()

    masker = DataMasker(mask_char=request.mask_char, strategy=request.strategy)
    result = masker.mask_text(request.text)

    elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)

    entities = (
        [
            MaskedEntitySchema(
                type=e.entity_type,
                start_index=e.start_index,
                end_index=e.end_index,
                replacement=e.replacement,
            )
            for e in result.entities
        ]
        if request.return_metadata
        else None
    )

    return MaskResponse(
        masked_text=result.masked_text,
        detected_entities_count=len(result.entities),
        entities=entities,
        processing_time_ms=elapsed_ms,
    )
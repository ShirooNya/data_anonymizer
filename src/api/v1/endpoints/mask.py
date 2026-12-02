import time

from fastapi import APIRouter

from src.engine.masker import DataMasker, MaskedEntityResult
from src.schemas.mask import (
    BatchMaskItemResponse,
    BatchMaskRequest,
    BatchMaskResponse,
    MaskedEntitySchema,
    MaskRequest,
    MaskResponse,
)

router = APIRouter(prefix="/mask", tags=["Masking"])


def _serialize_entities(
    entities: list[MaskedEntityResult],
    return_metadata: bool,
) -> list[MaskedEntitySchema] | None:
    if not return_metadata:
        return None
    return [
        MaskedEntitySchema(
            type=e.entity_type,
            start_index=e.start_index,
            end_index=e.end_index,
            replacement=e.replacement,
        )
        for e in entities
    ]


@router.post("/text", response_model=MaskResponse)
def mask_text_endpoint(request: MaskRequest) -> MaskResponse:
    start_time = time.perf_counter()

    masker = DataMasker(mask_char=request.mask_char, strategy=request.strategy)
    result = masker.mask_text(request.text)

    elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)

    return MaskResponse(
        masked_text=result.masked_text,
        detected_entities_count=len(result.entities),
        entities=_serialize_entities(result.entities, request.return_metadata),
        processing_time_ms=elapsed_ms,
    )


@router.post("/batch", response_model=BatchMaskResponse)
def mask_batch_endpoint(request: BatchMaskRequest) -> BatchMaskResponse:
    start_time = time.perf_counter()

    masker = DataMasker(mask_char=request.mask_char, strategy=request.strategy)
    results: list[BatchMaskItemResponse] = []
    total_entities = 0

    for text in request.texts:
        res = masker.mask_text(text)
        total_entities += len(res.entities)
        results.append(
            BatchMaskItemResponse(
                masked_text=res.masked_text,
                detected_entities_count=len(res.entities),
                entities=_serialize_entities(res.entities, request.return_metadata),
            )
        )

    elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)

    return BatchMaskResponse(
        results=results,
        total_detected_entities=total_entities,
        processing_time_ms=elapsed_ms,
    )
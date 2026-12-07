import asyncio
import time
from dataclasses import dataclass
from typing import Generic, TypeVar

from src.core.config import settings
from src.engine.loader import RuleSnapshot
from src.engine.masker import DataMasker, MaskedEntityResult, MaskingResult
from src.engine.patterns import EntityType
from src.schemas.mask import (
    BatchMaskItemResponse,
    BatchMaskRequest,
    BatchMaskResponse,
    MaskedEntitySchema,
    MaskRequest,
    MaskResponse,
)
from src.services.rule_service import RuleService


T = TypeVar("T", MaskResponse, BatchMaskResponse)


@dataclass(frozen=True)
class MaskOperationOutput(Generic[T]):
    payload: T
    rules_snapshot: RuleSnapshot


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
            strategy=e.strategy,
        )
        for e in entities
    ]


def _mask_batch_sync(
    masker: DataMasker,
    texts: list[str],
    entity_types: frozenset[EntityType] | None,
) -> list[MaskingResult]:
    return [masker.mask_text(text, entity_types=entity_types) for text in texts]


class MaskService:
    def __init__(
        self,
        rule_service: RuleService,
        thread_offload_char_threshold: int = settings.thread_offload_char_threshold,
    ):
        self.rule_service = rule_service
        self.thread_offload_char_threshold = thread_offload_char_threshold

    async def mask_text(self, request: MaskRequest) -> MaskOperationOutput[MaskResponse]:
        start_time = time.perf_counter()
        snapshot = await self.rule_service.get_active_rule_snapshot()
        masker = DataMasker(
            mask_char=request.mask_char,
            strategy=request.strategy,
            rules=snapshot.rules,
        )
        entity_types = frozenset(request.entity_types) if request.entity_types else None

        if len(request.text) >= self.thread_offload_char_threshold:
            result = await asyncio.to_thread(masker.mask_text, request.text, entity_types)
        else:
            result = masker.mask_text(request.text, entity_types=entity_types)

        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
        payload = MaskResponse(
            masked_text=result.masked_text,
            detected_entities_count=len(result.entities),
            entities=_serialize_entities(result.entities, request.return_metadata),
            processing_time_ms=elapsed_ms,
        )
        return MaskOperationOutput(payload=payload, rules_snapshot=snapshot)

    async def mask_batch(self, request: BatchMaskRequest) -> MaskOperationOutput[BatchMaskResponse]:
        start_time = time.perf_counter()
        snapshot = await self.rule_service.get_active_rule_snapshot()
        masker = DataMasker(
            mask_char=request.mask_char,
            strategy=request.strategy,
            rules=snapshot.rules,
        )
        entity_types = frozenset(request.entity_types) if request.entity_types else None
        total_chars = sum(len(text) for text in request.texts)

        if total_chars >= self.thread_offload_char_threshold:
            raw_results = await asyncio.to_thread(
                _mask_batch_sync, masker, request.texts, entity_types
            )
        else:
            raw_results = _mask_batch_sync(masker, request.texts, entity_types)

        results: list[BatchMaskItemResponse] = []
        total_entities = 0
        for res in raw_results:
            total_entities += len(res.entities)
            results.append(
                BatchMaskItemResponse(
                    masked_text=res.masked_text,
                    detected_entities_count=len(res.entities),
                    entities=_serialize_entities(res.entities, request.return_metadata),
                )
            )

        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
        payload = BatchMaskResponse(
            results=results,
            total_detected_entities=total_entities,
            processing_time_ms=elapsed_ms,
        )
        return MaskOperationOutput(payload=payload, rules_snapshot=snapshot)

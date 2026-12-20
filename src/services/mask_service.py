import asyncio
from collections import Counter
import time
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from src.cache.mask_cache import (
    CacheStatus,
    MaskResponseCache,
    build_batch_cache_key,
    build_mask_cache_key,
)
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
    cache_status: CacheStatus = "BYPASS"
    entity_counts: dict[str, int] = field(default_factory=dict)


def _count_entities(entities: list[MaskedEntityResult]) -> dict[str, int]:
    return dict(Counter(entity.entity_type.value for entity in entities))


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
        response_cache: MaskResponseCache | None = None,
        thread_offload_char_threshold: int = settings.thread_offload_char_threshold,
    ):
        self.rule_service = rule_service
        self.response_cache = response_cache
        self.thread_offload_char_threshold = thread_offload_char_threshold

    def _can_use_cache(self, use_cache: bool, snapshot: RuleSnapshot) -> bool:
        # Ответы на fallback-правилах не кэшируем, чтобы не закрепить устаревшее маскирование при сбое БД
        return (
            self.response_cache is not None
            and self.response_cache.is_active
            and use_cache
            and snapshot.source != "fallback"
        )

    async def mask_text(self, request: MaskRequest) -> MaskOperationOutput[MaskResponse]:
        start_time = time.perf_counter()
        snapshot = await self.rule_service.get_active_rule_snapshot()
        can_use_cache = self._can_use_cache(request.use_cache, snapshot)
        cache_key: str | None = None

        if can_use_cache and self.response_cache is not None:
            cache_key = build_mask_cache_key(request, snapshot.version)
            cached_entry = await self.response_cache.get_text(cache_key)
            if cached_entry is not None:
                elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
                payload = cached_entry.payload.model_copy(
                    update={"cached": True, "processing_time_ms": elapsed_ms}
                )
                return MaskOperationOutput(
                    payload=payload,
                    rules_snapshot=snapshot,
                    cache_status="HIT",
                    entity_counts=dict(cached_entry.entity_counts),
                )
        elif self.response_cache is not None:
            self.response_cache.record_bypass()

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

        entity_counts = _count_entities(result.entities)
        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
        payload = MaskResponse(
            masked_text=result.masked_text,
            detected_entities_count=len(result.entities),
            entities=_serialize_entities(result.entities, request.return_metadata),
            processing_time_ms=elapsed_ms,
            cached=False,
        )

        cache_status: CacheStatus = "BYPASS"
        if can_use_cache and cache_key is not None and self.response_cache is not None:
            await self.response_cache.set_text(cache_key, payload, entity_counts)
            cache_status = "MISS"

        return MaskOperationOutput(
            payload=payload,
            rules_snapshot=snapshot,
            cache_status=cache_status,
            entity_counts=entity_counts,
        )

    async def mask_batch(self, request: BatchMaskRequest) -> MaskOperationOutput[BatchMaskResponse]:
        start_time = time.perf_counter()
        snapshot = await self.rule_service.get_active_rule_snapshot()
        can_use_cache = self._can_use_cache(request.use_cache, snapshot)
        cache_key: str | None = None

        if can_use_cache and self.response_cache is not None:
            cache_key = build_batch_cache_key(request, snapshot.version)
            cached_entry = await self.response_cache.get_batch(cache_key)
            if cached_entry is not None:
                elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
                payload = cached_entry.payload.model_copy(
                    update={"cached": True, "processing_time_ms": elapsed_ms}
                )
                return MaskOperationOutput(
                    payload=payload,
                    rules_snapshot=snapshot,
                    cache_status="HIT",
                    entity_counts=dict(cached_entry.entity_counts),
                )
        elif self.response_cache is not None:
            self.response_cache.record_bypass()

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
        batch_counts: Counter[str] = Counter()
        for res in raw_results:
            total_entities += len(res.entities)
            batch_counts.update(entity.entity_type.value for entity in res.entities)
            results.append(
                BatchMaskItemResponse(
                    masked_text=res.masked_text,
                    detected_entities_count=len(res.entities),
                    entities=_serialize_entities(res.entities, request.return_metadata),
                )
            )

        entity_counts = dict(batch_counts)
        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)
        payload = BatchMaskResponse(
            results=results,
            total_detected_entities=total_entities,
            processing_time_ms=elapsed_ms,
            cached=False,
        )

        cache_status: CacheStatus = "BYPASS"
        if can_use_cache and cache_key is not None and self.response_cache is not None:
            await self.response_cache.set_batch(cache_key, payload, entity_counts)
            cache_status = "MISS"

        return MaskOperationOutput(
            payload=payload,
            rules_snapshot=snapshot,
            cache_status=cache_status,
            entity_counts=entity_counts,
        )

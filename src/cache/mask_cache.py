from collections import Counter
from collections.abc import Callable
import hashlib
import json
import logging
from typing import Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError
from redis.exceptions import RedisError

from src.cache.redis_client import RedisClientProtocol
from src.schemas.mask import (
    BatchMaskRequest,
    BatchMaskResponse,
    MaskRequest,
    MaskResponse,
)

logger = logging.getLogger(__name__)

CacheStatus = Literal["HIT", "MISS", "BYPASS"]


class CachedMaskEntry(BaseModel):
    payload: MaskResponse
    entity_counts: dict[str, int] = Field(default_factory=dict)


class CachedBatchEntry(BaseModel):
    payload: BatchMaskResponse
    entity_counts: dict[str, int] = Field(default_factory=dict)


_EntryT = TypeVar("_EntryT", CachedMaskEntry, CachedBatchEntry)
_PayloadT = TypeVar("_PayloadT", MaskResponse, BatchMaskResponse)


def _infer_text_entity_counts(payload: MaskResponse) -> dict[str, int]:
    if not payload.entities:
        return {}
    return dict(Counter(entity.type.value for entity in payload.entities))


def _infer_batch_entity_counts(payload: BatchMaskResponse) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for item in payload.results:
        if item.entities:
            counts.update(entity.type.value for entity in item.entities)
    return dict(counts)


def _hash_canonical_payload(payload: dict[str, object]) -> str:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_mask_cache_key(request: MaskRequest, rules_version: str) -> str:
    # Порядок и дубликаты в entity_types не влияют на результат — нормализуем ради cache hit rate
    entity_types = (
        sorted({entity_type.value for entity_type in request.entity_types})
        if request.entity_types
        else None
    )
    digest = _hash_canonical_payload(
        {
            "text": request.text,
            "strategy": request.strategy.value if request.strategy else None,
            "mask_char": request.mask_char,
            "entity_types": entity_types,
            "return_metadata": request.return_metadata,
        }
    )
    # Версия правил в ключе автоматически инвалидирует старые записи без KEYS * / FLUSHDB
    return f"sda:mask:text:v{rules_version}:{digest}"


def build_batch_cache_key(request: BatchMaskRequest, rules_version: str) -> str:
    entity_types = (
        sorted({entity_type.value for entity_type in request.entity_types})
        if request.entity_types
        else None
    )
    digest = _hash_canonical_payload(
        {
            "texts": request.texts,
            "strategy": request.strategy.value if request.strategy else None,
            "mask_char": request.mask_char,
            "entity_types": entity_types,
            "return_metadata": request.return_metadata,
        }
    )
    return f"sda:mask:batch:v{rules_version}:{digest}"


class MaskResponseCache:
    def __init__(
        self,
        client: RedisClientProtocol | None,
        ttl_seconds: int = 300,
        enabled: bool = True,
    ):
        self._client = client
        self.ttl_seconds = ttl_seconds
        self.enabled = enabled
        self._hits = 0
        self._misses = 0
        self._bypasses = 0
        self._errors = 0

    @property
    def is_active(self) -> bool:
        return self.enabled and self._client is not None

    def record_bypass(self) -> None:
        self._bypasses += 1

    async def _get_entry(
        self,
        key: str,
        entry_cls: type[_EntryT],
        legacy_cls: type[_PayloadT],
        infer_counts: Callable[[_PayloadT], dict[str, int]],
    ) -> _EntryT | None:
        if not self.enabled or self._client is None:
            return None

        try:
            raw = await self._client.get(key)
        except (RedisError, OSError) as exc:
            self._errors += 1
            logger.warning(
                "Redis read failed; falling back to uncached masking",
                extra={"error_type": type(exc).__name__, "cache_operation": "get"},
            )
            return None

        if raw is None:
            self._misses += 1
            return None

        try:
            parsed = entry_cls.model_validate_json(raw)
        except (ValidationError, ValueError):
            # Обратная совместимость со старыми записями Redis без обёртки entity_counts
            try:
                legacy_payload = legacy_cls.model_validate_json(raw)
            except (ValidationError, ValueError) as exc:
                self._errors += 1
                logger.warning(
                    "Cached payload failed schema validation; ignoring entry",
                    extra={"error_type": type(exc).__name__, "cache_operation": "get"},
                )
                return None
            parsed = entry_cls(
                payload=legacy_payload,
                entity_counts=infer_counts(legacy_payload),
            )

        self._hits += 1
        return parsed

    async def _set_model(self, key: str, payload: BaseModel) -> bool:
        if not self.enabled or self._client is None:
            return False

        try:
            await self._client.set(key, payload.model_dump_json(), ex=self.ttl_seconds)
        except (RedisError, OSError) as exc:
            self._errors += 1
            logger.warning(
                "Redis write failed; continuing without caching response",
                extra={"error_type": type(exc).__name__, "cache_operation": "set"},
            )
            return False
        return True

    async def get_text(self, key: str) -> CachedMaskEntry | None:
        return await self._get_entry(
            key, CachedMaskEntry, MaskResponse, _infer_text_entity_counts
        )

    async def set_text(
        self,
        key: str,
        payload: MaskResponse,
        entity_counts: dict[str, int] | None = None,
    ) -> bool:
        # Храним entity_counts рядом с ответом, чтобы не терять разбивку при return_metadata=False и HIT
        counts = (
            dict(entity_counts)
            if entity_counts is not None
            else _infer_text_entity_counts(payload)
        )
        return await self._set_model(
            key,
            CachedMaskEntry(payload=payload, entity_counts=counts),
        )

    async def get_batch(self, key: str) -> CachedBatchEntry | None:
        return await self._get_entry(
            key, CachedBatchEntry, BatchMaskResponse, _infer_batch_entity_counts
        )

    async def set_batch(
        self,
        key: str,
        payload: BatchMaskResponse,
        entity_counts: dict[str, int] | None = None,
    ) -> bool:
        counts = (
            dict(entity_counts)
            if entity_counts is not None
            else _infer_batch_entity_counts(payload)
        )
        return await self._set_model(
            key,
            CachedBatchEntry(payload=payload, entity_counts=counts),
        )

    async def ping(self) -> bool:
        if not self.enabled or self._client is None:
            return False
        try:
            return bool(await self._client.ping())
        except (RedisError, OSError) as exc:
            self._errors += 1
            logger.warning(
                "Healthcheck Redis probe failed",
                extra={"error_type": type(exc).__name__, "cache_operation": "ping"},
            )
            return False

    def status(self) -> dict[str, object]:
        total_lookups = self._hits + self._misses
        hit_rate = round(self._hits / total_lookups, 4) if total_lookups > 0 else 0.0
        return {
            "enabled": self.enabled,
            "ttl_seconds": self.ttl_seconds,
            "hits": self._hits,
            "misses": self._misses,
            "bypasses": self._bypasses,
            "errors": self._errors,
            "hit_rate": hit_rate,
        }

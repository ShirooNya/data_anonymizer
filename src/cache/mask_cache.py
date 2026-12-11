import hashlib
import json
import logging
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError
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

_ModelT = TypeVar("_ModelT", bound=BaseModel)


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

    async def _get_model(self, key: str, model_cls: type[_ModelT]) -> _ModelT | None:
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
            parsed = model_cls.model_validate_json(raw)
        except (ValidationError, ValueError) as exc:
            self._errors += 1
            logger.warning(
                "Cached payload failed schema validation; ignoring entry",
                extra={"error_type": type(exc).__name__, "cache_operation": "get"},
            )
            return None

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

    async def get_text(self, key: str) -> MaskResponse | None:
        return await self._get_model(key, MaskResponse)

    async def set_text(self, key: str, payload: MaskResponse) -> bool:
        return await self._set_model(key, payload)

    async def get_batch(self, key: str) -> BatchMaskResponse | None:
        return await self._get_model(key, BatchMaskResponse)

    async def set_batch(self, key: str, payload: BatchMaskResponse) -> bool:
        return await self._set_model(key, payload)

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

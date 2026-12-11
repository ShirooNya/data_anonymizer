import logging
from typing import Any, Protocol

import redis.asyncio as redis
from redis.exceptions import RedisError

from src.core.config import settings

logger = logging.getLogger(__name__)


class RedisClientProtocol(Protocol):
    async def get(self, name: str) -> str | None: ...
    async def set(self, name: str, value: str, ex: int | None = None) -> Any: ...
    async def ping(self) -> Any: ...
    async def aclose(self) -> None: ...


def create_redis_client() -> redis.Redis:
    # Короткие таймауты гарантируют быстрый fail-open, если Redis недоступен
    return redis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=settings.redis_connect_timeout,
        socket_timeout=settings.redis_socket_timeout,
    )


async def close_redis_client(client: RedisClientProtocol | None) -> None:
    if client is None:
        return
    try:
        await client.aclose()
    except (RedisError, OSError) as exc:
        logger.warning(
            "Failed to close Redis client cleanly",
            extra={"error_type": type(exc).__name__, "cache_operation": "close"},
        )

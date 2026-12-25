import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_mask_cache
from src.api.v1.router import api_v1_router
from src.cache.mask_cache import MaskResponseCache
from src.cache.redis_client import close_redis_client, create_redis_client
from src.core.config import settings
from src.core.logging import setup_logging
from src.db.session import engine, get_db
from src.engine.loader import rule_cache
from src.queue.rabbitmq import RabbitMQPublisher

setup_logging(settings.log_level)
logger = logging.getLogger(__name__)

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@asynccontextmanager
async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
    logger.info("Starting Data Anonymizer API")
    redis_client = create_redis_client()
    app_instance.state.redis = redis_client
    app_instance.state.mask_cache = MaskResponseCache(
        client=redis_client,
        ttl_seconds=settings.mask_cache_ttl_seconds,
        enabled=settings.mask_cache_enabled,
    )
    task_publisher = RabbitMQPublisher(settings)
    app_instance.state.task_publisher = task_publisher
    try:
        yield
    finally:
        await task_publisher.close()
        app_instance.state.task_publisher = None
        await close_redis_client(redis_client)
        app_instance.state.redis = None
        app_instance.state.mask_cache = None
        await engine.dispose()
        rule_cache.invalidate()
        logger.info("Stopped Data Anonymizer API")


app = FastAPI(
    title="Data Anonymizer API",
    version="0.3.1",
    lifespan=lifespan,
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next) -> Response:
    incoming_id = request.headers.get("X-Request-ID", "")
    request_id = incoming_id if _SAFE_REQUEST_ID_RE.match(incoming_id) else uuid.uuid4().hex
    request.state.request_id = request_id
    started = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception as exc:
        duration_ms = round((time.perf_counter() - started) * 1000, 3)
        logger.error(
            "Unhandled request error",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": 500,
                "duration_ms": duration_ms,
                "error_type": type(exc).__name__,
            },
        )
        raise

    duration_ms = round((time.perf_counter() - started) * 1000, 3)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = str(duration_ms)
    logger.info(
        "HTTP request completed",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response


@app.get("/health", tags=["Health"])
async def healthcheck(
    db: AsyncSession = Depends(get_db),
    mask_cache: MaskResponseCache = Depends(get_mask_cache),
) -> dict[str, object]:
    db_status = "up"
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = "down"
        logger.warning(
            "Healthcheck database probe failed",
            extra={"error_type": type(exc).__name__},
        )

    if not mask_cache.enabled:
        redis_status = "disabled"
    else:
        redis_status = "up" if await mask_cache.ping() else "down"

    overall_ok = db_status == "up" and redis_status in ("up", "disabled")
    return {
        "status": "ok" if overall_ok else "degraded",
        "database": db_status,
        "redis": redis_status,
        "rules_cache": rule_cache.status(),
        "response_cache": mask_cache.status(),
    }


app.include_router(api_v1_router, prefix="/api/v1")

import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.v1.router import api_v1_router
from src.core.config import settings
from src.core.logging import setup_logging
from src.db.session import engine, get_db
from src.engine.loader import rule_cache

setup_logging(settings.log_level)
logger = logging.getLogger(__name__)

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    logger.info("Starting Data Anonymizer API")
    try:
        yield
    finally:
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
async def healthcheck(db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    db_status = "up"
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = "down"
        logger.warning(
            "Healthcheck database probe failed",
            extra={"error_type": type(exc).__name__},
        )

    return {
        "status": "ok" if db_status == "up" else "degraded",
        "database": db_status,
        "rules_cache": rule_cache.status(),
    }


app.include_router(api_v1_router, prefix="/api/v1")

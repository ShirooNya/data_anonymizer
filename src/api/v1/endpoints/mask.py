from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response

from src.api.dependencies import get_mask_service, get_stats_service
from src.repositories.stats_repository import MaskingEventCreate
from src.schemas.mask import (
    BatchMaskRequest,
    BatchMaskResponse,
    MaskRequest,
    MaskResponse,
)
from src.services.mask_service import MaskService
from src.services.stats_service import StatsService

router = APIRouter(prefix="/mask", tags=["Masking"])


@router.post("/text", response_model=MaskResponse)
async def mask_text_endpoint(
    request: MaskRequest,
    raw_request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    service: MaskService = Depends(get_mask_service),
    stats_service: StatsService = Depends(get_stats_service),
) -> MaskResponse:
    output = await service.mask_text(request)
    response.headers["X-Rules-Source"] = output.rules_snapshot.source
    response.headers["X-Rules-Version"] = output.rules_snapshot.version
    response.headers["X-Cache"] = output.cache_status

    event = MaskingEventCreate(
        request_id=getattr(raw_request.state, "request_id", None),
        operation_type="text",
        batch_size=1,
        total_entities=output.payload.detected_entities_count,
        entity_counts=output.entity_counts,
        cache_status=output.cache_status,
        rules_source=output.rules_snapshot.source,
        rules_version=output.rules_snapshot.version,
        processing_time_ms=output.payload.processing_time_ms,
    )
    background_tasks.add_task(stats_service.record_event_safe, event)
    return output.payload


@router.post("/batch", response_model=BatchMaskResponse)
async def mask_batch_endpoint(
    request: BatchMaskRequest,
    raw_request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    service: MaskService = Depends(get_mask_service),
    stats_service: StatsService = Depends(get_stats_service),
) -> BatchMaskResponse:
    output = await service.mask_batch(request)
    response.headers["X-Rules-Source"] = output.rules_snapshot.source
    response.headers["X-Rules-Version"] = output.rules_snapshot.version
    response.headers["X-Cache"] = output.cache_status

    event = MaskingEventCreate(
        request_id=getattr(raw_request.state, "request_id", None),
        operation_type="batch",
        batch_size=len(request.texts),
        total_entities=output.payload.total_detected_entities,
        entity_counts=output.entity_counts,
        cache_status=output.cache_status,
        rules_source=output.rules_snapshot.source,
        rules_version=output.rules_snapshot.version,
        processing_time_ms=output.payload.processing_time_ms,
    )
    background_tasks.add_task(stats_service.record_event_safe, event)
    return output.payload

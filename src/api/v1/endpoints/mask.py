from fastapi import APIRouter, Depends, Response

from src.api.dependencies import get_mask_service
from src.schemas.mask import (
    BatchMaskRequest,
    BatchMaskResponse,
    MaskRequest,
    MaskResponse,
)
from src.services.mask_service import MaskService

router = APIRouter(prefix="/mask", tags=["Masking"])


@router.post("/text", response_model=MaskResponse)
async def mask_text_endpoint(
    request: MaskRequest,
    response: Response,
    service: MaskService = Depends(get_mask_service),
) -> MaskResponse:
    output = await service.mask_text(request)
    response.headers["X-Rules-Source"] = output.rules_snapshot.source
    response.headers["X-Rules-Version"] = output.rules_snapshot.version
    response.headers["X-Cache"] = output.cache_status
    return output.payload


@router.post("/batch", response_model=BatchMaskResponse)
async def mask_batch_endpoint(
    request: BatchMaskRequest,
    response: Response,
    service: MaskService = Depends(get_mask_service),
) -> BatchMaskResponse:
    output = await service.mask_batch(request)
    response.headers["X-Rules-Source"] = output.rules_snapshot.source
    response.headers["X-Rules-Version"] = output.rules_snapshot.version
    response.headers["X-Cache"] = output.cache_status
    return output.payload

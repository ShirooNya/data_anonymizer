from fastapi import APIRouter

from src.api.v1.endpoints.mask import router as mask_router

api_v1_router = APIRouter()
api_v1_router.include_router(mask_router)
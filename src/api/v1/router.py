from fastapi import APIRouter

from src.api.v1.endpoints.mask import router as mask_router
from src.api.v1.endpoints.rules import router as rules_router
from src.api.v1.endpoints.stats import router as stats_router
from src.api.v1.endpoints.tasks import router as tasks_router

api_v1_router = APIRouter()
api_v1_router.include_router(mask_router)
api_v1_router.include_router(rules_router)
api_v1_router.include_router(stats_router)
api_v1_router.include_router(tasks_router)
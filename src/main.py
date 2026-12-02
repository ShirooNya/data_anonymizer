from fastapi import FastAPI

from src.api.v1.router import api_v1_router

app = FastAPI(
    title="Data Anonymizer API",
    version="0.3.0",
)

app.include_router(api_v1_router, prefix="/api/v1")
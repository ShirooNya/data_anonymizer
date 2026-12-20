from pydantic import BaseModel, Field


class CacheStatsSchema(BaseModel):
    hits: int = Field(..., ge=0)
    misses: int = Field(..., ge=0)
    bypasses: int = Field(..., ge=0)
    hit_ratio: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Доля попаданий в кэш: hits / (hits + misses); 0.0 при отсутствии обращений к кэшу.",
    )


class LatencyStatsSchema(BaseModel):
    avg: float = Field(..., ge=0.0)
    p95: float = Field(..., ge=0.0)


class StatsResponse(BaseModel):
    total_requests: int = Field(..., ge=0)
    total_texts_processed: int = Field(..., ge=0)
    total_entities_detected: int = Field(..., ge=0)
    avg_entities_per_request: float = Field(..., ge=0.0)
    entities_by_type: dict[str, int] = Field(default_factory=dict)
    cache: CacheStatsSchema
    latency_ms: LatencyStatsSchema

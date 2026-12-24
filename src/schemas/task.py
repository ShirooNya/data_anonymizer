import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from src.db.models.task import TaskStatus


class TaskUploadResponse(BaseModel):
    task_id: uuid.UUID
    status: TaskStatus
    file_ext: str
    file_size_bytes: int = Field(..., ge=0)
    created_at: datetime


class TaskStatusResponse(BaseModel):
    task_id: uuid.UUID
    status: TaskStatus
    progress: int = Field(..., ge=0, le=100)
    file_ext: str
    file_size_bytes: int = Field(..., ge=0)
    total_entities: int = Field(..., ge=0)
    error_code: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    lead_time_ms: float | None = Field(default=None, ge=0)

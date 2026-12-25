from urllib.parse import quote

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    postgres_user: str
    postgres_password: str
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = Field(default=0, ge=0)
    redis_connect_timeout: float = Field(default=1.0, gt=0)
    redis_socket_timeout: float = Field(default=1.0, gt=0)

    rabbitmq_user: str = "guest"
    rabbitmq_password: str = "guest"
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_exchange: str = "mask_tasks.exchange"
    rabbitmq_queue: str = "mask_tasks"
    rabbitmq_routing_key: str = "mask.task"
    rabbitmq_dlx_exchange: str = "mask_tasks.dlx"
    rabbitmq_dlq: str = "mask_tasks.dlq"
    rabbitmq_dlq_routing_key: str = "mask.task.dead"
    rabbitmq_prefetch_count: int = Field(default=1, ge=1)
    rabbitmq_connect_timeout: float = Field(default=3.0, gt=0)

    task_storage_dir: str = "/data/tasks"
    task_max_upload_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    task_chunk_chars: int = Field(default=65536, ge=1024)
    task_max_line_chars: int = Field(default=1024 * 1024, ge=4096)
    task_progress_step: int = Field(default=10, ge=1, le=50)
    task_worker_max_retries: int = Field(default=2, ge=0)

    log_level: str = "INFO"
    db_connect_timeout: float = Field(default=3.0, gt=0)
    rules_cache_ttl_seconds: float = Field(default=60.0, gt=0)
    rules_fallback_ttl_seconds: float = Field(default=10.0, gt=0)
    mask_cache_enabled: bool = True
    mask_cache_ttl_seconds: int = Field(default=300, gt=0)
    thread_offload_char_threshold: int = Field(default=4096, ge=0)

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    @property
    def rabbitmq_url(self) -> str:
        user = quote(self.rabbitmq_user, safe="")
        password = quote(self.rabbitmq_password, safe="")
        return f"amqp://{user}:{password}@{self.rabbitmq_host}:{self.rabbitmq_port}/"


settings = Settings()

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


settings = Settings()

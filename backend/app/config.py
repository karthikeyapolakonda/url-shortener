import json
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration sourced from env vars or a local .env file."""

    app_name: str = "Stub URL Shortener API"
    environment: str = "local"
    api_version: str = "1.0.0"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/url_shortener"
    db_pool_recycle_seconds: int = 1800
    db_echo: bool = False

    base_url: str = "http://localhost:8000"
    frontend_origins: list[str] = ["http://localhost:3000"]
    trusted_hosts: list[str] = ["*"]

    jwt_secret_key: str = "change-this-secret-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30

    redis_url: str = "redis://localhost:6379/0"
    redis_cache_ttl_seconds: int = 3600
    redis_connect_timeout_seconds: float = 2.0
    redis_socket_timeout_seconds: float = 2.0

    rate_limit_enabled: bool = True
    metrics_enabled: bool = True

    short_code_length: int = Field(default=7, ge=4, le=32)
    max_generation_retries: int = Field(default=5, ge=1, le=20)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("frontend_origins", "trusted_hosts", mode="before")
    @classmethod
    def parse_string_list(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            return json.loads(stripped)
        return [item.strip() for item in stripped.split(",") if item.strip()]


settings = Settings()

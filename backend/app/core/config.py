import json
import os
import socket
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration sourced from environment variables or a local .env file."""

    app_name: str = "Stub URL Shortener Platform API"
    environment: str = "local"
    api_version: str = "3.0.0"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/url_shortener"
    read_database_url: str | None = None
    # Sized safely so (replicas x workers x (pool+overflow)) stays under PgBouncer/Postgres limits
    db_pool_size: int = Field(default=10, ge=1, le=200)
    db_max_overflow: int = Field(default=10, ge=0, le=200)
    db_pool_timeout_seconds: float = Field(default=10.0, gt=0)
    db_pool_recycle_seconds: int = 1800
    db_pool_pre_ping: bool = True
    # When true, fail startup fast if SQLite or memory:// Redis is configured (for real-infra benchmarks)
    strict_infra_mode: bool = False
    db_use_pgbouncer: bool = False
    db_use_null_pool: bool = False
    db_statement_cache_size: int | None = Field(default=None, ge=0)
    db_command_timeout_seconds: float = Field(default=15.0, gt=0)
    db_slow_query_ms: float = Field(default=100.0, ge=0.0)
    db_echo: bool = False
    db_query_metrics_enabled: bool = True
    sqlite_wal_mode: bool = True
    sqlite_busy_timeout_ms: int = Field(default=15000, ge=500)

    base_url: str = "http://localhost:8000"
    frontend_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    trusted_hosts: Annotated[list[str], NoDecode] = ["*"]
    trust_proxy_headers: bool = False
    trusted_proxy_hops: int = Field(default=1, ge=1, le=10)
    trusted_geo_country_header: str | None = None
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024, le=50_000_000)

    jwt_secret_key: str = "change-this-secret-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=1, le=10080)
    refresh_token_expire_days: int = Field(default=14, ge=1, le=90)
    password_reset_expire_minutes: int = Field(default=30, ge=5, le=1440)
    email_verification_expire_hours: int = Field(default=24, ge=1, le=168)
    # Only return reset/verification tokens in API response for local dev/testing (NEVER in production)
    expose_dev_tokens: bool = False
    default_user_max_links: int = Field(default=10_000, ge=1, le=1_000_000)
    default_user_api_quota_per_minute: int = Field(default=120, ge=1, le=100_000)
    api_key_touch_interval_seconds: int = Field(default=60, ge=0, le=3600)

    cache_enabled: bool = True
    redis_enabled: bool = True
    redis_url: str = "redis://localhost:6379/0"
    redis_cache_url: str | None = None
    redis_streams_url: str | None = None
    redis_max_connections: int = Field(default=200, ge=10, le=5000)
    redis_cache_ttl_seconds: int = Field(default=3600, ge=1)
    redis_negative_cache_ttl_seconds: int = Field(default=60, ge=1)
    redis_connect_timeout_seconds: float = Field(default=1.0, gt=0)
    redis_socket_timeout_seconds: float = Field(default=1.0, gt=0)
    redis_pubsub_poll_timeout_seconds: float = Field(default=1.0, gt=0)
    redis_pubsub_socket_timeout_seconds: float = Field(default=5.0, gt=0)
    redis_circuit_breaker_threshold: int = Field(default=5, ge=1)
    redis_circuit_breaker_cooldown_seconds: float = Field(default=10.0, gt=0)
    in_memory_redis_max_keys: int = Field(default=100_000, ge=100)

    l1_cache_enabled: bool = True
    l1_cache_max_size: int = Field(default=20_000, ge=100)
    l1_cache_ttl_seconds: float = Field(default=60.0, gt=0)
    l1_cache_negative_ttl_seconds: float = Field(default=5.0, gt=0)
    l1_negative_cache_ttl_seconds: float = Field(default=5.0, gt=0)
    cache_pubsub_enabled: bool = True
    cache_prewarm_limit: int = Field(default=1000, ge=0, le=100_000)
    qr_cache_max_size: int = Field(default=1024, ge=32, le=50_000)

    user_cache_ttl_seconds: float = Field(default=30.0, ge=0)
    user_cache_max_size: int = Field(default=10_000, ge=100)

    # Durable analytics pipeline
    analytics_enabled: bool = True
    analytics_backend: Literal["streams", "outbox", "memory"] = "outbox"
    analytics_delivery_policy: Literal["durable", "best_effort"] = "durable"
    analytics_worker_in_process: bool = True
    analytics_batch_size: int = Field(default=500, ge=1, le=10_000)
    analytics_adaptive_batch_max: int = Field(default=2000, ge=100, le=20_000)
    analytics_flush_interval_ms: int = Field(default=200, ge=25, le=10_000)
    analytics_outbox_idle_max_ms: int = Field(default=5000, ge=100, le=300_000)
    analytics_queue_max_size: int = Field(default=200_000, ge=100)
    analytics_max_retries: int = Field(default=5, ge=1, le=20)
    analytics_retry_base_ms: int = Field(default=100, ge=10, le=10_000)
    analytics_stream_key: str = "stream:v1:clicks"
    analytics_dlq_stream_key: str = "stream:v1:clicks:dlq"
    analytics_consumer_group: str = "cg_analytics_v1"
    analytics_consumer_name: str = Field(
        default_factory=lambda: f"worker-{socket.gethostname()}-{os.getpid()}"
    )
    analytics_claim_idle_ms: int = Field(default=30_000, ge=100)
    analytics_stream_maxlen: int = Field(default=2_000_000, ge=1000)
    analytics_outbox_retention_hours: int = Field(default=24, ge=1, le=720)
    analytics_store_raw_events: bool = True
    analytics_raw_event_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    analytics_rollup_enabled: bool = True
    analytics_breakdown_cache_ttl_seconds: float = Field(default=10.0, ge=0.0, le=300.0)
    analytics_breakdown_cache_max_size: int = Field(default=512, ge=16, le=10_000)
    analytics_ip_hash_salt: str = "change-this-analytics-salt-in-production"

    expiration_worker_enabled: bool = True
    expiration_cleanup_interval_seconds: float = Field(default=60.0, gt=0)
    expiration_batch_size: int = Field(default=500, ge=1, le=10_000)
    expiration_hard_delete: bool = False
    expiration_lock_ttl_seconds: int = Field(default=55, ge=5, le=600)

    fast_redirect_enabled: bool = True

    rate_limit_enabled: bool = True
    login_rate_limit_per_minute: int = Field(default=5, ge=1)
    register_rate_limit_per_minute: int = Field(default=3, ge=1)
    redirect_rate_limit_per_minute: int = Field(default=120, ge=1)
    create_link_rate_limit_per_minute: int = Field(default=20, ge=1)
    update_link_rate_limit_per_minute: int = Field(default=30, ge=1)
    delete_link_rate_limit_per_minute: int = Field(default=30, ge=1)
    abuse_report_rate_limit_per_minute: int = Field(default=10, ge=1)

    metrics_enabled: bool = True
    ops_stats_enabled: bool = True
    access_log_enabled: bool = True
    access_log_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    slow_request_threshold_ms: float = Field(default=250.0, ge=0.0)
    redirect_cache_control: str = "private, no-store"

    short_code_length: int = Field(default=7, ge=4, le=32)
    max_generation_retries: int = Field(default=5, ge=1, le=20)
    max_url_length: int = Field(default=2048, ge=16, le=2048)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("database_url", "read_database_url", mode="before")
    @classmethod
    def normalize_asyncpg_url(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        raw = value.strip()
        if not raw:
            return value
        parts = urlsplit(raw)
        scheme = parts.scheme.lower()
        if scheme in ("postgres", "postgresql"):
            scheme = "postgresql+asyncpg"
        if scheme != "postgresql+asyncpg":
            return raw
        # Translate libpq-only query params (common in Neon/Render URLs) that crash asyncpg.connect()
        params = parse_qsl(parts.query, keep_blank_values=True)
        has_ssl = any(k == "ssl" for k, _ in params)
        cleaned: list[tuple[str, str]] = []
        for key, val in params:
            if key == "channel_binding":
                continue
            if key == "sslmode":
                if not has_ssl:
                    cleaned.append(("ssl", val))
                    has_ssl = True
                continue
            cleaned.append((key, val))
        return urlunsplit((scheme, parts.netloc, parts.path, urlencode(cleaned), parts.fragment))

    @field_validator("db_statement_cache_size", mode="before")
    @classmethod
    def parse_optional_int(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("analytics_consumer_name", mode="before")
    @classmethod
    def normalize_consumer_name(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return f"worker-{socket.gethostname()}-{os.getpid()}"
        return value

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

    @property
    def effective_redis_cache_url(self) -> str:
        return self.redis_cache_url or self.redis_streams_url or self.redis_url

    @property
    def effective_redis_streams_url(self) -> str:
        return self.redis_streams_url or self.redis_cache_url or self.redis_url

    @model_validator(mode="after")
    def validate_production_secret(self) -> "Settings":
        if self.redis_pubsub_socket_timeout_seconds <= self.redis_pubsub_poll_timeout_seconds:
            raise ValueError(
                "REDIS_PUBSUB_SOCKET_TIMEOUT_SECONDS must exceed REDIS_PUBSUB_POLL_TIMEOUT_SECONDS"
            )
        if self.environment.lower() == "production":
            if self.jwt_secret_key == "change-this-secret-in-production" or len(self.jwt_secret_key) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a random secret of at least 32 characters in production"
                )
            if self.analytics_ip_hash_salt == "change-this-analytics-salt-in-production":
                raise ValueError("ANALYTICS_IP_HASH_SALT must be customized in production")
            if self.expose_dev_tokens:
                raise ValueError("EXPOSE_DEV_TOKENS must be false in production")
        if self.strict_infra_mode:
            if self.database_url.startswith("sqlite"):
                raise ValueError("STRICT_INFRA_MODE forbids SQLite DATABASE_URL; use postgresql+asyncpg://")
            if self.redis_enabled:
                if self.effective_redis_cache_url.startswith("memory://"):
                    raise ValueError("STRICT_INFRA_MODE forbids memory:// REDIS_CACHE_URL; use redis:// or rediss://")
                if self.analytics_backend == "streams" and self.effective_redis_streams_url.startswith("memory://"):
                    raise ValueError(
                        "STRICT_INFRA_MODE forbids memory:// REDIS_STREAMS_URL for streams backend"
                    )
        return self


settings = Settings()

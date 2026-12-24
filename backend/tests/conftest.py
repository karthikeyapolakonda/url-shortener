from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

_TEST_DB = Path(__file__).parent / "_pytest_url_shortener.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_DB.as_posix()}"
os.environ["REDIS_URL"] = "memory://"
os.environ["REDIS_CACHE_URL"] = "memory://"
os.environ["REDIS_STREAMS_URL"] = "memory://"
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-pytest-suite-only-123456"
os.environ["ANALYTICS_IP_HASH_SALT"] = "pytest-analytics-salt-123456"
os.environ["ACCESS_LOG_ENABLED"] = "false"
os.environ["RATE_LIMIT_ENABLED"] = "true"
os.environ["TRUST_PROXY_HEADERS"] = "false"
os.environ["EXPIRATION_WORKER_ENABLED"] = "true"
os.environ["OPS_STATS_ENABLED"] = "true"
os.environ["EXPOSE_DEV_TOKENS"] = "true"

from app.cache import redis_cache_gateway, redis_streams_gateway, reset_local_caches_for_tests  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.monitoring.metrics import reset_db_query_counts  # noqa: E402
from app.services.analytics_service import analytics_buffer  # noqa: E402
from app.services.qr_service import clear_qr_cache  # noqa: E402
from app.workers.expiration_worker import expiration_worker  # noqa: E402


@pytest.fixture(autouse=True)
async def reset_state():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    settings.cache_enabled = True
    settings.redis_enabled = True
    settings.redis_cache_url = "memory://"
    settings.redis_streams_url = "memory://"
    settings.l1_cache_enabled = True
    settings.rate_limit_enabled = True
    settings.trust_proxy_headers = False
    settings.expose_dev_tokens = True
    settings.analytics_enabled = True
    settings.analytics_backend = "memory"
    settings.analytics_delivery_policy = "durable"
    settings.analytics_worker_in_process = True
    settings.analytics_store_raw_events = True
    settings.analytics_batch_size = 500
    settings.analytics_flush_interval_ms = 250
    settings.analytics_raw_event_sample_rate = 1.0
    settings.analytics_rollup_enabled = True
    settings.analytics_max_retries = 3
    settings.fast_redirect_enabled = True
    settings.cache_prewarm_limit = 500
    settings.cache_pubsub_enabled = True
    settings.expiration_worker_enabled = True
    settings.expiration_hard_delete = False
    settings.expiration_batch_size = 500
    settings.register_rate_limit_per_minute = 30
    settings.login_rate_limit_per_minute = 30
    settings.create_link_rate_limit_per_minute = 200
    settings.update_link_rate_limit_per_minute = 200
    settings.delete_link_rate_limit_per_minute = 200
    settings.redirect_rate_limit_per_minute = 500
    settings.abuse_report_rate_limit_per_minute = 50
    settings.max_request_body_bytes = 1_048_576
    reset_local_caches_for_tests()
    redis_cache_gateway.reset_for_tests()
    redis_streams_gateway.reset_for_tests()
    analytics_buffer.reset_for_tests()
    expiration_worker.reset_for_tests()
    clear_qr_cache()
    reset_db_query_counts()
    yield
    await analytics_buffer.flush_all()


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver", follow_redirects=False) as ac:
        yield ac


async def register_and_auth(client: httpx.AsyncClient, email: str = "dev@example.com") -> dict[str, str]:
    resp = await client.post("/api/auth/register", json={"email": email, "password": "StrongPassword123!"})
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}

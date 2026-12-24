from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from .api.routes import admin, analytics, auth, domains, health, links, redirect
from .cache import evict_local_l1, invalidation_bus, redis_cache_gateway, redis_streams_gateway
from .core.config import settings
from .core.exceptions import register_exception_handlers
from .core.logging import configure_logging
from .db.session import close_database, get_pool_stats
from .middleware.asgi import (
    BodySizeLimitASGIMiddleware,
    MetricsASGIMiddleware,
    RequestContextASGIMiddleware,
    SecurityHeadersASGIMiddleware,
)
from .middleware.fast_redirect import FastRedirectASGIMiddleware
from .monitoring.metrics import (
    DB_POOL_CHECKED_OUT,
    DB_POOL_OVERFLOW,
    DB_POOL_SIZE,
    generate_metrics_payload,
)
from .services.analytics_service import analytics_buffer
from .services.url_service import prewarm_top_links
from .workers.expiration_worker import expiration_worker

configure_logging(settings.log_level)
logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    invalidation_bus.start(evict_local_l1)
    analytics_buffer.start()
    expiration_worker.start()
    prewarmed = await prewarm_top_links()
    logger.info(
        "application.startup",
        environment=settings.environment,
        cache_enabled=settings.cache_enabled,
        redis_mode=redis_cache_gateway.mode,
        redis_cache_mode=redis_cache_gateway.mode,
        redis_streams_mode=redis_streams_gateway.mode,
        analytics_backend=settings.analytics_backend,
        analytics_consumer_name=settings.analytics_consumer_name,
        analytics_delivery_policy=settings.analytics_delivery_policy,
        fast_redirect=settings.fast_redirect_enabled,
        prewarmed_links=prewarmed,
        analytics_batch_size=settings.analytics_batch_size,
        expiration_worker=settings.expiration_worker_enabled,
    )
    try:
        yield
    finally:
        await expiration_worker.stop()
        await analytics_buffer.stop()
        await invalidation_bus.stop()
        await redis_cache_gateway.close()
        await redis_streams_gateway.close()
        await close_database()
        logger.info("application.shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=settings.api_version,
        description=(
            "Production-style modular-monolith FastAPI URL shortener platform with pure-ASGI fast redirects, "
            "async PostgreSQL/PgBouncer pooling & read-replica routing, L1+L2 Redis caching with Pub/Sub "
            "invalidation, singleflight coalescing, durable Redis Streams / transactional outbox click analytics "
            "with DLQ & reconciliation, refresh-token rotation, API keys, RBAC, custom domains, QR codes, "
            "abuse reporting, atomic Lua rate limiting, and multiprocess Prometheus observability."
        ),
        lifespan=lifespan,
    )

    if settings.trusted_hosts != ["*"]:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)

    app.add_middleware(BodySizeLimitASGIMiddleware)
    app.add_middleware(SecurityHeadersASGIMiddleware)
    app.add_middleware(RequestContextASGIMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.frontend_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    if settings.metrics_enabled:
        app.add_middleware(MetricsASGIMiddleware)

        @app.get("/metrics", include_in_schema=False)
        async def metrics() -> Response:
            pool_stats = get_pool_stats()
            DB_POOL_SIZE.set(pool_stats["size"])
            DB_POOL_CHECKED_OUT.set(pool_stats["checked_out"])
            DB_POOL_OVERFLOW.set(pool_stats["overflow"])
            payload, media_type = generate_metrics_payload()
            return Response(payload, media_type=media_type)

    # Outermost fast path for unprotected GET /{short_code} bypasses FastAPI router/DI overhead
    if settings.fast_redirect_enabled:
        app.add_middleware(FastRedirectASGIMiddleware)

    # Mount both backward-compatible /api/* and versioned /api/v1/* endpoints
    for prefix in ("/api", "/api/v1"):
        app.include_router(auth.router, prefix=prefix)
        app.include_router(links.router, prefix=prefix)
        app.include_router(analytics.router, prefix=prefix)
        app.include_router(domains.router, prefix=prefix)
        app.include_router(admin.router, prefix=prefix)

    app.include_router(health.router)
    app.include_router(redirect.router)
    return app


app = create_app()

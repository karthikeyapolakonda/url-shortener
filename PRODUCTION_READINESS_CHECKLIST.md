# Production Readiness Checklist — Stub URL Shortener (`v3.0.0`)

**Updated:** `2026-12-25` | Use this checklist before labeling the deployment production-ready.

---

## 1. Application & Security

- [x] Argon2id password hashing off event loop
- [x] Rotating refresh tokens with reuse-attack revocation + logout JTI blacklist
- [x] `X-API-Key` SHA-256 hashing, scopes (`links:read`, `links:write`, `analytics:read`), instant revocation
- [x] Atomic Redis Lua rate limiting + rightmost trusted `X-Forwarded-For` extraction
- [x] `STRICT_INFRA_MODE=true` rejects SQLite and `memory://` in `docker-compose.yml`
- [x] Stranded `analytics_outbox` fallback rows in `streams` mode fixed + regression-tested (`86/86` pytest, `87.46%` cov)
- [ ] **Rotate Upstash Redis password** previously pasted in conversation history
- [ ] Wrap `receive()` in `BodySizeLimitASGIMiddleware` to enforce limit on chunked requests without `Content-Length` (`AUD-04`)
- [ ] Verify `EXPOSE_DEV_TOKENS=false`, `JWT_SECRET_KEY` ≥ 64 random chars, `ANALYTICS_IP_HASH_SALT` random, `ALLOWED_ORIGINS` locked down
- [ ] Add live DNS TXT verification (`dnspython`) before enabling public multi-tenant custom domains

## 2. Real Infrastructure Validation (`BLOCKED` Locally)

- [ ] Install WSL2 + Ubuntu 24.04 + Docker Desktop (or provision an approved Linux ARM64/x86_64 VM)
- [ ] Run `python benchmark_reports/real_infra_phase11/preflight.py` → `0 FAIL`
- [ ] Run `bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh --skip-soak --max-users 1000`
- [ ] Verify Alembic `upgrade head` → `downgrade -1` → `upgrade head` on PostgreSQL 16
- [ ] Verify zero `DuplicatePreparedStatementError` through PgBouncer transaction pooling
- [ ] Verify `redis-cache` (`allkeys-lru`, no persistence) and `redis-streams` (`noeviction`, AOF `everysec`) policies
- [ ] Pass all 7 real Compose fault-injection checks (`fault_injection_real_infra.py`)
- [ ] Confirm `5m`, `15m`, and `30m` real PG16 + Redis 7 soak stability with flat heap RSS & balanced reconciliation
- [ ] Confirm GitHub Actions `integration-postgres-redis.yml` passes green on push

## 3. Operations & Monitoring

- [x] Set Render Health Check Path & UptimeRobot target to `/health/live` (zero DB wake-ups)
- [x] `/metrics` restricted to RFC1918 networks in Nginx configs
- [x] 5 Grafana dashboards & `alerts.yml` validated against `metrics.py`
- [ ] Configure external alert delivery (Slack/PagerDuty/email) in Grafana Alertmanager
- [ ] Schedule automated PostgreSQL backups + tested restore drill
- [ ] Move `AnalyticsService.get_breakdown()` TTL cache to Redis L2 for cross-replica consistency (`AUD-09`)

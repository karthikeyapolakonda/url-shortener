# API Documentation — Stub URL Shortener (`v3.0.0`)

All management routes are mounted under **both** `/api/*` (backward-compatible) and `/api/v1/*` (versioned). Redirect and health routes sit at the root. Interactive OpenAPI docs are served at `/docs` and `/redoc`.

---

## 1. Authentication & Security

- **Bearer JWT:** `Authorization: Bearer <access_token>` (full user access; `logout` revokes `jti`).
- **API Key:** `X-API-Key: stb_<prefix>_<secret>` (hashed SHA-256 at rest, instant revocation, per-key `rate_limit_per_minute`, scoped permissions: `links:read`, `links:write`, `analytics:read`). Key/account management endpoints require Bearer JWT.
- **Standard Headers:** Responses include `X-Request-ID`, `X-Correlation-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy` (plus HSTS on HTTPS).
- **Rate Limits:** Atomic Redis Lua fixed-window buckets; exceeding returns `429 Too Many Requests` with `Retry-After`.

---

## 2. Health, Ops & Metrics

| Method | Path | Auth | Response | Purpose |
|---|---|---|---|---|
| `GET` | `/health/live` | None | `200` `HealthCheck` | Liveness probe (zero DB/Redis dependency; use for UptimeRobot/Render) |
| `GET` | `/health/ready` | None | `200` / `503` | Readiness probe checking DB, read replica, `redis_cache`, `redis_streams`, workers |
| `GET` / `HEAD` | `/health` | None | `200` / `503` | Alias for readiness probe |
| `GET` | `/api/ops/stats` | None* | `200` JSON | Runtime telemetry (no secrets/DSNs); `404` when `OPS_STATS_ENABLED=false` |
| `GET` | `/metrics` | RFC1918 ACL (Nginx) | `200` Prometheus | Multiprocess Prometheus scrape endpoint |

---

## 3. Redirects (Root)

| Method | Path | Auth | Responses | Notes |
|---|---|---|---|---|
| `GET` | `/{short_code}` | None | `307`, `401` (HTML unlock), `404`, `410`, `429` | Pure-ASGI fast path for unprotected active links; optional `?password=` |
| `POST` | `/{short_code}/unlock` | None | `307`, `401`, `410`, `429` | Form field `password` for protected links |

---

## 4. Auth (`/api/auth` | `/api/v1/auth`)

| Method | Path | Auth | Request Body | Status |
|---|---|---|---|---|
| `POST` | `/auth/register` | None | `UserCreate` (`email`, `password` ≥ 8) | `201` `Token`, `409` duplicate |
| `POST` | `/auth/login` | None | Form `username`, `password` | `200` `Token`, `401` invalid |
| `POST` | `/auth/refresh` | None | `RefreshRequest` (`refresh_token`) | `200` `Token`, `401` reused/revoked |
| `POST` | `/auth/logout` | JWT / Key | `LogoutRequest` (optional `refresh_token`) | `204` |
| `POST` | `/auth/password-reset/request` | None | `PasswordResetRequest` (`email`) | `200` |
| `POST` | `/auth/password-reset/confirm` | None | `PasswordResetConfirm` (`token`, `new_password`) | `200` / `400` |
| `POST` | `/auth/verify-email/request` | Bearer JWT | — | `200` |
| `POST` | `/auth/verify-email/confirm` | None | `EmailVerifyConfirm` (`token`) | `200` / `400` |
| `GET` | `/auth/me` | JWT / Key | — | `200` `UserOut` |
| `POST` | `/auth/api-keys` | Bearer JWT | `APIKeyCreate` (`name`, `scopes`, `rate_limit_per_minute`, `expires_in_days`) | `201` `APIKeyCreatedOut` |
| `GET` | `/auth/api-keys` | Bearer JWT | — | `200` `list[APIKeyOut]` |
| `POST` | `/auth/api-keys/{key_id}/rotate` | Bearer JWT | — | `200` `APIKeyCreatedOut`, `404` |
| `DELETE` | `/auth/api-keys/{key_id}` | Bearer JWT | — | `204` / `404` |

---

## 5. Links (`/api/links` | `/api/v1/links`)

| Method | Path | Scope | Notes / Status |
|---|---|---|---|
| `POST` | `/links` | `links:write` | `LinkCreate` (`url`, optional `custom_code`, `expires_in_days`, `title`, `description`, `tags`, `password`, `domain_id`) + optional `Idempotency-Key` header → `201`, `403`, `404`, `409`, `429`, `503` |
| `POST` | `/links/bulk` | `links:write` | `LinkBulkCreate` (`1–100` items) in batched tx → `201` `LinkBulkCreateOut` |
| `DELETE` | `/links/bulk` | `links:write` | `LinkBulkDelete` (`1–100` `short_codes`) → `200` `LinkBulkDeleteOut` |
| `GET` | `/links` | `links:read` | Pagination (`skip`/`limit` or keyset `cursor`, `include_total`), filters (`q`, `is_active`, `tag`, `expired`), sort (`created_at`, `clicks`, `short_code`) → `200` `LinkListOut` |
| `GET` | `/links/{short_code}` | `links:read` | `200` `LinkOut`, `404` |
| `GET` | `/links/{short_code}/qr` | `links:read` | Query `format=svg\|png`, `size=64..1024`, `download=bool` → `200` cached 24h |
| `PATCH` | `/links/{short_code}` | `links:write` | `LinkUpdate` (supports optimistic locking via `expected_version` → `409`) → `200` `LinkOut` |
| `DELETE` | `/links/{short_code}` | `links:write` | Deletes link and invalidates + fences cache → `204` / `404` |

---

## 6. Analytics, Domains & Admin (`/api` | `/api/v1`)

| Method | Path | Auth / Scope | Response / Notes |
|---|---|---|---|
| `GET` | `/analytics/summary` | `analytics:read` | `AnalyticsSummaryOut` (`top_limit=1..50`) |
| `GET` | `/analytics/popular` | `analytics:read` | `list[PopularLinkOut]` (`limit=1..100`) |
| `GET` | `/analytics/timeseries` | `analytics:read` | `list[TimeSeriesPoint]` (`hour`/`day` from `click_rollups`) |
| `GET` | `/analytics/breakdown` | `analytics:read` | `AnalyticsBreakdownOut` (bounded LRU+TTL `10 s` + singleflight cache) |
| `GET` | `/analytics/export` | `analytics:read` | Formula-injection-safe `text/csv` attachment |
| `GET` | `/analytics/pipeline/reconciliation` | Admin RBAC | Accepted vs flushed vs pending vs DLQ reconciliation |
| `POST` / `GET` | `/domains` | JWT / Key | Register (`201`, `409`) or list owned custom domains |
| `POST` | `/domains/{domain_id}/verify` | JWT / Key | Query param `token` verified via `secrets.compare_digest` |
| `DELETE` | `/domains/{domain_id}` | JWT / Key | `204` / `404` |
| `POST` | `/abuse/reports` | Public (RL) | File abuse report (`201`, hashed reporter IP) |
| `GET` / `PATCH` | `/admin/abuse/reports[/{id}]` | Admin RBAC | Review/resolve report (optional `deactivate_link` + cache fence) |
| `POST` / `GET` / `DELETE` | `/admin/blocklist[/{domain}]` | Admin RBAC | Manage blocked domains (`audit_logs` recorded) |
| `POST` | `/admin/links/{short_code}/deactivate` | Admin RBAC | Force deactivate + flag abuse + invalidate/fence cache |
| `GET` | `/admin/audit-logs` | Admin RBAC | Recent admin/auth audit trail (`limit=1..500`) |
| `GET` | `/admin/analytics/dlq` | Admin RBAC | Unresolved/historical dead-lettered analytics events |

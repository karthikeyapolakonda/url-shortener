# Security Audit Report

**Scope:** OWASP Top 10 / API Security review of `backend/app/` (`FastAPI` v`3.0.0`), `nginx/`, `docker-compose.yml`, and deployment hygiene.  
**Verification:** All fixes verified by `pytest` (`85 passed`, **`87.64%`** coverage) including `backend/tests/security/test_audit_regressions.py`, `test_security.py`, `test_hardening_and_flows.py`, and `test_efficiency_optimizations.py` (+ `7/7` Locust framework guard tests).

---

## 1. Threat Model

- **Assets:** User credentials (Argon2id), JWT access/refresh tokens, SHA-256 hashed API keys, short-link ownership & target URLs, click analytics (PII-minimized via salted SHA-256 `ip_hash`), admin blocklist/abuse/DLQ controls.
- **Trust boundaries:** Untrusted internet client → reverse proxy (Nginx / Render) → FastAPI/ASGI app → PostgreSQL / PgBouncer & dual Redis instances.
- **Key attackers:** Unauthenticated scrapers/brute-forcers, spoofed-header rate-limit bypassers, cross-tenant authenticated users (IDOR), holders of leaked read-only API keys, malicious URL submitters (phishing / open-redirect / cloud metadata redirects).

---

## 2. Findings, Severity, Fixes & Evidence

| ID | Severity | OWASP Category | Finding | Fix Applied | Test Evidence |
|---|---|---|---|---|---|
| SEC-01 | **High** | A07 / API4 (Rate-limit bypass) | `nginx/nginx.conf` appends `$proxy_add_x_forwarded_for` on the right, but `rate_limiter.py` and `fast_redirect.py` read `parts[0]` (leftmost client-controlled header), allowing trivial IP spoofing. | Added `TRUSTED_PROXY_HOPS` (default `1`) and shared `extract_client_ip()` reading `parts[-hops]`. | `test_xff_rightmost_trusted_hop_blocks_rate_limit_spoofing` PASSED |
| SEC-02 | **High** | A01 / API1 (Broken Function/Scope Auth) | `api_key_scopes` and `api_keys.rate_limit_per_minute` were stored/parsed but **never enforced**; a `links:read` API key could create/delete links, read analytics, and mint full-scope API keys via `POST /api/auth/api-keys`. | Enforced atomic Redis per-key rate limits inside `get_current_user`, `enforce_api_key_scope()` on link & analytics routes (`links:read`, `links:write`, `analytics:read`), and `require_bearer_jwt()` on API-key CRUD & email-verification token routes. | `test_api_key_scope_enforcement_rate_limit_and_no_escalation` PASSED |
| SEC-03 | **High** | A07 / API2 (Auth & Expiration Bypass) | `verify_link_password()` omitted `expires_at` checks (expired protected links still unlocked via `POST /{code}/unlock`), and `GET /{code}?password=` used the `redirect` limit (`120/min`) instead of `login` (`5/min`). | Added `verify_link_password_status()` returning `410 Gone` for expired links on both paths; enforced `login` rate-limit bucket on `GET ?password=`. | `test_password_protected_link_expiration_and_login_rate_limit` PASSED |
| SEC-04 | **Medium** | A03 (Injection / Header Reflection) | Untrusted `X-Request-Id` was echoed into headers, structured logs, and interpolated directly into a raw f-string JSON body in `fast_redirect.py` `429` responses. | Added shared `sanitize_request_id()` (`^[A-Za-z0-9._:-]{1,64}$`) used in both `asgi.py` and `fast_redirect.py`. | `test_request_id_sanitization_prevents_json_and_header_injection` PASSED |
| SEC-05 | **Medium** | API4 (Missing Rate Limits) | `POST /auth/password-reset/confirm`, `POST /auth/verify-email/confirm`, and `POST /domains/{id}/verify` had no rate limiting. | Added `rate_limiter.check("login", request)` to all three endpoints. | `test_confirm_and_domain_verify_endpoints_rate_limited` PASSED |
| SEC-06 | **Medium** | A01 / Open Redirect & Metadata Tricks | `detect_suspicious_url()` did not reject backslash authority tricks (`https://example.com\@evil.com`) or `169.254.170.2`, `fd00:ec2::254`, `metadata.azure.com`. | Added backslash authority pattern and expanded blocked cloud metadata host list. | `test_suspicious_url_blocks_backslash_and_cloud_metadata_hosts` PASSED |
| SEC-07 | **Info** | Secret Hygiene (Operational) | During live setup, the user pasted their Upstash Redis token into chat. No token was written to disk or committed to Git. | Redacted from all replies/files. **Action required:** user should reset the Upstash database password in Upstash Console and update `REDIS_CACHE_URL` on Render. | Verified clean `git status` & no secret literals in repo |
| SEC-08 | **Low** | A05 (Security Misconfiguration) | Production-infrastructure benchmarks could accidentally run against SQLite or `memory://` Redis if an env var was misspelled. | Added `STRICT_INFRA_MODE=true` startup validator in `config.py` (enabled in `docker-compose.yml`), plus `test_api_key_core_lookup_blocks_revoked_and_expired_keys` verifying instant revocation on the Core JOIN path. | `test_strict_infra_mode_blocks_sqlite_and_memory_redis` PASSED |

---

## 3. Existing Controls Verified Intact

- **SQL injection:** SQLAlchemy parameterized queries; dynamic raw multi-row insert in `analytics_service.py` uses positional `$1/$2` (PG) / `?` (SQLite) bind parameters exclusively.
- **XSS / HTML escaping:** Password-gate HTML escapes `short_code` via `html.escape(..., quote=True)`. CSP `default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, HSTS on HTTPS.
- **CSV formula injection:** `sanitize_csv_cell()` prefixes `=`, `+`, `-`, `@`, `\t`, `\r` in `/analytics/export`.
- **QR download filename:** Sanitized via `re.sub(r"[^A-Za-z0-9_-]", "", short_code)`.
- **Tenant / RBAC isolation:** `get_owned_link_by_code`, `find_verified_owned_domain_ids`, `owner_user_id` on token revocation, `require_admin` on `/admin/*` and `/analytics/pipeline/reconciliation`.
- **Refresh-token rotation & reuse:** SHA-256 hashed DB tokens, atomic conditional `UPDATE ... WHERE revoked_at IS NULL`, full user token-family revocation on replay (`test_concurrent_refresh_rotation_and_password_reset`).
- **CORS & secrets:** Env-driven `FRONTEND_ORIGINS`; production startup validator rejects default/short `JWT_SECRET_KEY`, default `ANALYTICS_IP_HASH_SALT`, and `EXPOSE_DEV_TOKENS=true`.
- **No server-side SSRF fetching:** Service validates and stores URLs only; never crawls or fetches submitted destinations.
- **Nginx `/metrics` restriction:** `nginx.conf` & `nginx.benchmark.conf` allow `/metrics` only from localhost / RFC1918 private networks.

---

## 4. Residual Risks

1. **Redis fail-open:** Rate limiting and JWT `jti` revocation fail open if Redis is down (trading strict enforcement for availability during cache outage).
2. **Domain verification token in query parameter:** `POST /api/domains/{domain_id}/verify?token=...` risks token exposure in upstream access logs; migrate to JSON body in a future breaking API version.
3. **Chunked body size:** `BodySizeLimitASGIMiddleware` checks `Content-Length` only; rely on Nginx `client_max_body_size 1m` for streaming/chunked uploads.
4. **No `localhost` / RFC1918 redirect block:** Intentionally left unblocked so local dev/tests work; add strict public-IP-only egress filtering if deploying as a public multi-tenant SaaS.
5. **No dependency CVE scan executed:** `pip-audit` / `trivy` are not installed locally; add to CI.
6. **Nginx edge rate limit vs `TRUSTED_PROXY_HOPS`:** When adding a CDN (e.g., Cloudflare) in front of Nginx, increment `TRUSTED_PROXY_HOPS` accordingly (e.g., `2`).

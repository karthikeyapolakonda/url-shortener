# Security Review & Hardening Summary

## Controls Verified & Implemented

| Risk Area | Control | Verification |
|---|---|---|
| **Password storage** | Argon2id (`pwdlib[argon2]`), offloaded off event loop via `anyio.to_thread.run_sync` | Unit & auth integration tests |
| **Token confusion / replay** | Explicit `typ: "access"` vs `typ: "refresh"` claims, `jti` revocation in Redis on logout, refresh-token **rotation + reuse detection** (revokes all user refresh tokens on replay!) | `test_refresh_rotation_reuse_detection_and_logout`, `test_refresh_token_cannot_be_used_as_access_token` |
| **API key exposure** | `stb_<prefix>_<secret>` generated via CSPRNG; only SHA-256 hash stored; raw key shown once at creation; constant-time comparison via `secrets.compare_digest` | `test_api_keys_lifecycle_and_auth` |
| **IDOR / Broken Access Control** | Every link, domain, and API key query scopes by `owner_id == current_user.id`; admin routes require `role == "admin"` (`403`) | `test_idor_cross_user_isolation`, `test_abuse_reporting_blocklist_and_admin_rbac` |
| **Unsafe redirects / phishing URLs** | Strict `http`/`https` schemes only, max 2,048 chars, blocks control chars, `userinfo@host`, embedded credentials, `javascript:`/`data:`/`file:`, and admin `blocked_domains`. Never fetches destination URLs | `test_unsafe_url_schemes_and_userinfo_phishing_blocked` |
| **CSV formula injection** | Leading `=`, `+`, `-`, `@`, `\t`, `\r` neutralized with leading `'` on `/api/analytics/export` | `test_csv_formula_injection_sanitized`, `test_analytics_timeseries_breakdown_privacy_and_csv_export` |
| **PII minimization** | New click writes store salted SHA-256 `ip_hash` only (`ip_address=None`) | Verified directly in SQLite `click_events` table |
| **Request smuggling / DoS** | `BodySizeLimitASGIMiddleware` (`413 Payload Too Large`), atomic Lua fixed-window rate limits per IP/user/bucket | `test_oversized_body_rejected_with_413` |
| **HTTP security headers** | `nosniff`, `DENY`, `strict-origin-when-cross-origin`, `Permissions-Policy`, `CSP`, `HSTS` (on HTTPS), `X-Request-ID`, `X-Correlation-ID` | `test_security_headers_and_correlation_id` |
| **Production config guardrails** | Refuses startup in `ENVIRONMENT=production` with default `JWT_SECRET_KEY`, default `ANALYTICS_IP_HASH_SALT`, or `EXPOSE_DEV_TOKENS=true` | `Settings.validate_production_secret()` |

## Remaining Hardening Recommendations

- Pair `POST /api/domains/{id}/verify` with live DNS TXT verification (`dnspython`) before accepting custom-domain traffic in public multi-tenant deployments.
- Add automated `pip-audit` blocking once dependency advisories are triaged in CI (currently informational).
- Use an external KMS/Secrets Manager (e.g., Vault, AWS Secrets Manager) for `JWT_SECRET_KEY`, `ANALYTICS_IP_HASH_SALT`, and DB credentials.

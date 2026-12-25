# Test Data & Fixture Setup Instructions

Use **dedicated non-personal test accounts and test-owned links only**. Never reuse real user accounts or delete pre-existing links.

## 1. Create a dedicated test account (local or staging only)
```powershell
$BASE = "http://127.0.0.1:8000"  # or your staging HTTPS URL
$body = @{ email = "loadtest+bot@example.com"; password = "<STRONG_UNIQUE_PASSWORD>" } | ConvertTo-Json
$reg = Invoke-RestMethod -Method Post -Uri "$BASE/api/auth/register" -ContentType "application/json" -Body $body
$TOKEN = $reg.access_token
```

## 2. Create API keys for each permission tier (`APIKeyUser`)
`POST /api/auth/api-keys` requires a **Bearer JWT** (API keys cannot mint other API keys):
- **Read-only key** (`TEST_API_KEY_READ`): `{"name":"lt-read","scopes":["links:read","analytics:read"],"rate_limit_per_minute":600}`
- **Read+write key** (`TEST_API_KEY_WRITE`): `{"name":"lt-write","scopes":["links:read","links:write","analytics:read"],"rate_limit_per_minute":600}`
- **Low-quota key** (`TEST_API_KEY_LIMITED`): `{"name":"lt-limited","scopes":["links:read"],"rate_limit_per_minute":5}` *(used to verify `429` without exhausting production quotas)*

Store values strictly in environment variables (never commit `.env`).

## 3. Seed short-code fixture file (`SHORT_CODES_FILE`)
Create a JSON file (e.g., `loadtest/locust/test_data/local_codes.json` — gitignored if private):

```json
{
  "expected_location_prefix": "https://example.com/loadtest/",
  "hot_codes": ["abc1234", "def5678", "ghi9012"],
  "less_frequent_codes": ["jkl3456", "mno7890"]
}
```

- All target URLs must point to safe dummy destinations (e.g. `https://example.com/loadtest/...`).
- **Do NOT claim a cold-cache test** unless the server restarted with `CACHE_PREWARM_LIMIT=0` and the keys have never been requested. Never run `FLUSHDB` on shared Redis.
- On staging/production, create 10–20 dedicated test links once and reuse them across smoke tests.
- Links created dynamically during write runs are tracked in memory (`MAX_CREATED_LINKS_PER_RUN`) and deleted **only** via `DELETE /api/links/bulk` when `CLEANUP_CREATED_LINKS=true`.

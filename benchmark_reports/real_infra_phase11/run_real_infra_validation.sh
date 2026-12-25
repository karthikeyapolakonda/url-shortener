#!/usr/bin/env bash
# Phase 11 turnkey real-infrastructure validation script (Linux / WSL2 + Docker Compose).
#
# Runs strictly against an isolated LOCAL Docker Compose stack (PostgreSQL 16, PgBouncer,
# dual Redis 7, Nginx, 2x FastAPI replicas, 2x analytics workers, cleanup worker, Prometheus,
# Grafana, and opt-in distributed Locust). NEVER targets Render, Neon, Upstash, or Vercel.
#
# Usage:
#   bash benchmark_reports/real_infra_phase11/run_real_infra_validation.sh [--skip-soak] [--max-users 1000]
#
# Requirements:
#   - docker + docker compose v2
#   - python3 with backend deps installed (asyncpg, sqlalchemy, httpx, redis, pwdlib, argon2-cffi)
#     OR active backend venv at backend/.venv

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
RAW_DIR="${SCRIPT_DIR}/raw"
DATA_DIR="${SCRIPT_DIR}/data"
LOCUST_OUT_DIR="${RAW_DIR}/locust"
OVERRIDE_FILE="${SCRIPT_DIR}/benchmark_env.override.yml"

SKIP_SOAK=false
VALIDATE_ONLY=false
MAX_USERS="${MAX_USERS:-1000}"
SEED_COUNT="${SEED_LINK_COUNT:-100000}"
LOCUST_WORKERS="${LOCUST_WORKERS:-2}"
STAGE_DURATION="${STAGE_DURATION:-60s}"
WORKLOAD="${LOADTEST_WORKLOAD:-mixed}"
SOAK_5M_DURATION="${SOAK_5M_DURATION:-5m}"
SOAK_15M_DURATION="${SOAK_15M_DURATION:-15m}"
SOAK_30M_DURATION="${SOAK_30M_DURATION:-30m}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-soak)
      SKIP_SOAK=true
      shift
      ;;
    --validate-only)
      VALIDATE_ONLY=true
      shift
      ;;
    --max-users)
      [[ $# -ge 2 ]] || { echo "Missing value for --max-users" >&2; exit 2; }
      MAX_USERS="$2"
      shift 2
      ;;
    --seed-count)
      [[ $# -ge 2 ]] || { echo "Missing value for --seed-count" >&2; exit 2; }
      SEED_COUNT="$2"
      shift 2
      ;;
    --workers)
      [[ $# -ge 2 ]] || { echo "Missing value for --workers" >&2; exit 2; }
      LOCUST_WORKERS="$2"
      shift 2
      ;;
    --stage-duration)
      [[ $# -ge 2 ]] || { echo "Missing value for --stage-duration" >&2; exit 2; }
      STAGE_DURATION="$2"
      shift 2
      ;;
    --workload)
      [[ $# -ge 2 ]] || { echo "Missing value for --workload" >&2; exit 2; }
      WORKLOAD="$2"
      shift 2
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

validate_int_range() {
  local name="$1" val="$2" min="$3" max="$4"
  if [[ ! "${val}" =~ ^[1-9][0-9]*$ ]]; then
    echo "INVALID ${name}='${val}': must be a positive integer without leading zeros." >&2
    exit 2
  fi
  if (( val < min || val > max )); then
    echo "INVALID ${name}=${val}: must be between ${min} and ${max}." >&2
    exit 2
  fi
}

validate_int_range "max_users" "${MAX_USERS}" 1 1000
validate_int_range "locust_workers" "${LOCUST_WORKERS}" 1 4
validate_int_range "seed_count" "${SEED_COUNT}" 5000 100000
if [[ ! "${STAGE_DURATION}" =~ ^([1-9][0-9]?s|[1-5]m)$ ]]; then
  echo "INVALID stage_duration='${STAGE_DURATION}': must match 1s-99s or 1m-5m." >&2
  exit 2
fi
if [[ ! "${WORKLOAD}" =~ ^(mixed|anonymous)$ ]]; then
  echo "INVALID workload='${WORKLOAD}': must be 'mixed' or 'anonymous'." >&2
  exit 2
fi

if [[ "${VALIDATE_ONLY}" == "true" ]]; then
  echo "INPUTS VALID: max_users=${MAX_USERS} locust_workers=${LOCUST_WORKERS} seed_count=${SEED_COUNT} stage_duration=${STAGE_DURATION} workload=${WORKLOAD}"
  exit 0
fi

mkdir -p "${RAW_DIR}" "${DATA_DIR}" "${LOCUST_OUT_DIR}"
# Least-privilege permissions compatible with locustio/locust non-root UID 1000 & runner read access
if chown 1000:1000 "${LOCUST_OUT_DIR}" 2>/dev/null; then
  chmod 0755 "${LOCUST_OUT_DIR}"
elif sudo -n chown 1000:1000 "${LOCUST_OUT_DIR}" 2>/dev/null; then
  sudo -n chmod 0755 "${LOCUST_OUT_DIR}"
else
  chmod 0775 "${LOCUST_OUT_DIR}" 2>/dev/null || chmod 0777 "${LOCUST_OUT_DIR}"
fi

# Pick Python interpreter (prefer backend venv if present)
if [[ -x "${REPO_ROOT}/backend/.venv/bin/python" ]]; then
  PY="${REPO_ROOT}/backend/.venv/bin/python"
else
  PY="python3"
fi

# Ephemeral run-scoped secrets (never persisted to git, never printed)
export POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-$(openssl rand -hex 20)}"
export JWT_SECRET_KEY="${JWT_SECRET_KEY:-$(openssl rand -hex 32)}"
export ANALYTICS_IP_HASH_SALT="${ANALYTICS_IP_HASH_SALT:-$(openssl rand -hex 24)}"
export GRAFANA_ADMIN_PASSWORD="${GRAFANA_ADMIN_PASSWORD:-$(openssl rand -hex 12)}"
export NGINX_CONFIG="./nginx/nginx.benchmark.conf"

SAMPLER_PID=""
cleanup() {
  if [[ -n "${SAMPLER_PID}" ]]; then
    kill "${SAMPLER_PID}" 2>/dev/null || true
    wait "${SAMPLER_PID}" 2>/dev/null || true
  fi
  rm -f "${OVERRIDE_FILE}"
}
trap cleanup EXIT

log() {
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"
}

snapshot_infra() {
  local tag="$1"
  local out="${RAW_DIR}/infra_${tag}.txt"
  {
    echo "=== TAG: ${tag} ($(date -u +%Y-%m-%dT%H:%M:%SZ)) ==="
    echo "--- docker stats ---"
    docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.NetIO}}' || true
    echo "--- pg_stat_activity ---"
    docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T postgres \
      psql -U postgres -d url_shortener -c \
      "SELECT state, count(*) FROM pg_stat_activity GROUP BY state ORDER BY state;" || true
    echo "--- pgbouncer SHOW POOLS / SHOW STATS ---"
    PGPASSWORD="${POSTGRES_PASSWORD}" timeout 5 docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T -e PGPASSWORD pgbouncer \
      psql -h 127.0.0.1 -p 5432 -U postgres pgbouncer -c "SHOW POOLS;" -c "SHOW STATS;" || true
    echo "--- redis-cache INFO memory/stats ---"
    docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T redis-cache \
      redis-cli INFO memory | grep -E 'used_memory_human|maxmemory_human|maxmemory_policy|evicted_keys' || true
    docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T redis-cache \
      redis-cli INFO stats | grep -E 'keyspace_hits|keyspace_misses|instantaneous_ops_per_sec' || true
    echo "--- redis-streams INFO persistence/memory ---"
    docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T redis-streams \
      redis-cli INFO persistence | grep -E 'aof_enabled|aof_current_size|aof_last_write_status' || true
    docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T redis-streams \
      redis-cli INFO memory | grep -E 'used_memory_human|maxmemory_human|maxmemory_policy|evicted_keys' || true
    docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T redis-streams \
      redis-cli XPENDING stream:v1:clicks cg_analytics_v1 || true
    echo "--- /api/ops/stats ---"
    curl -fsS http://127.0.0.1:8000/api/ops/stats || true
    echo ""
  } > "${out}"
}

cd "${REPO_ROOT}"

log "Step 1: Preflight Docker & host architecture checks"
command -v docker >/dev/null || { echo "BLOCKED: docker not installed." >&2; exit 1; }
docker info --format 'Docker {{.ServerVersion}} | Arch={{.Architecture}} | CPUs={{.NCPU}} | Mem={{.MemTotal}}' | tee "${RAW_DIR}/host_docker_info.txt"
uname -a | tee -a "${RAW_DIR}/host_docker_info.txt"
"${PY}" -c "import asyncpg, httpx, redis, sqlalchemy, pwdlib" || {
  echo "BLOCKED: ${PY} missing backend deps (asyncpg, httpx, redis, sqlalchemy, pwdlib)." >&2
  exit 1
}

log "Step 2: Validate Compose configs & start base stack with production-default limits"
docker compose -f docker-compose.yml config -q
docker compose -f docker-compose.yml -f loadtest/locust/docker-compose.locust.yml --profile loadtest config -q
NGINX_CONFIG="./nginx/nginx.conf" docker compose -f docker-compose.yml up -d --build

log "Waiting for /health/ready == 200 (strict PG16 + dual Redis 7)"
for i in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8000/health/ready >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
curl -fsS http://127.0.0.1:8000/health/ready | tee "${RAW_DIR}/health_ready_initial.json"
echo ""

log "Step 3: Independent container image/arch + PostgreSQL 16 + dual Redis 7 verification"
docker compose ps -q | xargs -r docker inspect --format '{{.Name}} | Image={{.Config.Image}} | OS={{.Platform}}' | tee "${RAW_DIR}/container_architectures.txt" || true
docker compose exec -T postgres psql -U postgres -d url_shortener -c "SELECT version();" | tee "${RAW_DIR}/pg_version.txt"
docker compose exec -T redis-cache redis-cli CONFIG GET maxmemory-policy appendonly | tee "${RAW_DIR}/redis_cache_policy.txt"
docker compose exec -T redis-streams redis-cli CONFIG GET maxmemory-policy appendonly appendfsync | tee "${RAW_DIR}/redis_streams_policy.txt"
timeout 5 docker compose exec -T redis-cache redis-cli --latency -c 10 | tee "${RAW_DIR}/redis_cache_latency.txt" || true
timeout 5 docker compose exec -T redis-streams redis-cli --latency -c 10 | tee "${RAW_DIR}/redis_streams_latency.txt" || true

log "Step 4: Assert STRICT_INFRA_MODE=true & non-memory Redis modes"
docker compose exec -T api-1 sh -c 'env | grep -E "^(STRICT_INFRA_MODE|ANALYTICS_BACKEND|DB_USE_PGBOUNCER|DB_USE_NULL_POOL)="' 2>/dev/null \
  || docker compose exec -T api sh -c 'env | grep -E "^(STRICT_INFRA_MODE|ANALYTICS_BACKEND|DB_USE_PGBOUNCER|DB_USE_NULL_POOL)="'
curl -fsS http://127.0.0.1:8000/api/ops/stats | "${PY}" -c '
import json, sys
d = json.load(sys.stdin)
assert d["redis_cache"]["mode"] == "redis", d["redis_cache"]
assert d["redis_streams"]["mode"] == "redis", d["redis_streams"]
print("VERIFIED: redis_cache=redis, redis_streams=redis, analytics_backend=", d["analytics"].get("backend"))
'

log "Step 5: Verify Alembic upgrade -> downgrade -1 -> upgrade idempotency"
docker compose run --rm --no-deps migrate alembic current | tee "${RAW_DIR}/alembic_verify.txt"
docker compose run --rm --no-deps migrate alembic downgrade -1 | tee -a "${RAW_DIR}/alembic_verify.txt"
docker compose run --rm --no-deps migrate alembic upgrade head | tee -a "${RAW_DIR}/alembic_verify.txt"

log "Step 6: Run validate_real_infra.py (PG16 + PgBouncer + dual Redis 7 + auth/cache/RBAC)"
DATABASE_URL="postgresql+asyncpg://postgres:${POSTGRES_PASSWORD}@127.0.0.1:6432/url_shortener" \
DB_USE_PGBOUNCER="true" \
DB_USE_NULL_POOL="true" \
REDIS_CACHE_URL="redis://127.0.0.1:6379/0" \
REDIS_STREAMS_URL="redis://127.0.0.1:6380/0" \
TARGET_API_URL="http://127.0.0.1:8000" \
ENVIRONMENT="production" \
EXPOSE_DEV_TOKENS="false" \
"${PY}" benchmark_reports/postgres_redis/validate_real_infra.py

log "Step 7: Seed ${SEED_COUNT} realistic URLs + 50 expired URLs + scoped API keys (direct PG 5432)"
DATABASE_URL="postgresql+asyncpg://postgres:${POSTGRES_PASSWORD}@127.0.0.1:5432/url_shortener" \
DB_USE_PGBOUNCER="false" \
DB_USE_NULL_POOL="true" \
REDIS_ENABLED="false" \
TARGET_API_URL="http://127.0.0.1:8000" \
ENVIRONMENT="production" \
EXPOSE_DEV_TOKENS="false" \
SEED_LINK_COUNT="${SEED_COUNT}" \
"${PY}" benchmark_reports/real_infra_phase11/seed_real_infra.py

# shellcheck disable=SC1091
source "${DATA_DIR}/bench_env.sh"

log "Step 7b: PostgreSQL EXPLAIN (ANALYZE, BUFFERS) on seeded 100K schema + index sizes"
SAMPLE_CODE="$("${PY}" -c 'import json; print(json.load(open("benchmark_reports/real_infra_phase11/data/codes.json"))["hot_codes"][0])')"
BENCH_OWNER_ID="$(docker compose exec -T postgres psql -U postgres -d url_shortener -tAc "SELECT owner_id FROM links WHERE short_code = '${SAMPLE_CODE}' LIMIT 1;" | tr -d '[:space:]')"
docker compose exec -T postgres psql -U postgres -d url_shortener \
  -c "ANALYZE links;" \
  -c "EXPLAIN (ANALYZE, BUFFERS) SELECT id, short_code, original_url, is_active, expires_at, (password_hash IS NOT NULL) FROM links WHERE short_code = '${SAMPLE_CODE}';" \
  -c "EXPLAIN (ANALYZE, BUFFERS) SELECT id, short_code FROM links WHERE is_active = true ORDER BY created_at DESC LIMIT 20;" \
  -c "EXPLAIN (ANALYZE, BUFFERS) SELECT id, short_code FROM links WHERE owner_id = ${BENCH_OWNER_ID:-1} ORDER BY created_at DESC, id DESC LIMIT 20;" \
  -c "EXPLAIN (ANALYZE, BUFFERS) SELECT id, short_code FROM links WHERE owner_id = ${BENCH_OWNER_ID:-1} AND is_active = true ORDER BY created_at DESC, id DESC LIMIT 20;" \
  -c "EXPLAIN (ANALYZE, BUFFERS) SELECT id, event_id, short_code FROM analytics_outbox WHERE status = 'pending' AND next_retry_at <= now() ORDER BY id ASC LIMIT 500 FOR UPDATE SKIP LOCKED;" \
  -c "SELECT indexname, pg_size_pretty(pg_relation_size(indexname::regclass)) AS size FROM pg_indexes WHERE tablename = 'links' ORDER BY indexname;" \
  | tee "${RAW_DIR}/pg_explain_analyze.txt"

log "Step 7c: Verify production-default rate limiting returns HTTP 429 before applying benchmark override"
RL_429="$("${PY}" -c "
import httpx, json
code = json.load(open('benchmark_reports/real_infra_phase11/data/codes.json'))['hot_codes'][0]
c429 = 0
with httpx.Client(base_url='http://127.0.0.1:8000', follow_redirects=False, timeout=5.0) as cl:
    for _ in range(135):
        if cl.get(f'/{code}').status_code == 429:
            c429 += 1
print(c429)
")"
echo "rate_limit_429_count_in_135_reqs=${RL_429}" | tee "${RAW_DIR}/rate_limit_verify.txt"
test "${RL_429}" -gt 0 || log "WARNING: Expected at least one HTTP 429 under default 120/min redirect limit."

log "Step 8: Apply temporary single-IP benchmark override (keeps RATE_LIMIT_ENABLED=true so Redis INCR path is measured)"
cat > "${OVERRIDE_FILE}" <<'EOF'
services:
  api:
    environment:
      ACCESS_TOKEN_EXPIRE_MINUTES: "120"
      LOGIN_RATE_LIMIT_PER_MINUTE: "10000"
      REGISTER_RATE_LIMIT_PER_MINUTE: "10000"
      REDIRECT_RATE_LIMIT_PER_MINUTE: "1000000"
      CREATE_LINK_RATE_LIMIT_PER_MINUTE: "1000000"
      UPDATE_LINK_RATE_LIMIT_PER_MINUTE: "1000000"
      DELETE_LINK_RATE_LIMIT_PER_MINUTE: "1000000"
EOF
NGINX_CONFIG="./nginx/nginx.benchmark.conf" docker compose -f docker-compose.yml -f "${OVERRIDE_FILE}" up -d api nginx
for i in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8000/health/ready >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
snapshot_infra "baseline_idle"

log "Step 9: Run real Docker Compose fault-injection suite"
TARGET_API_URL="http://127.0.0.1:8000" "${PY}" benchmark_reports/real_infra_phase11/fault_injection_real_infra.py

log "Step 10: Progressive distributed Locust stages (100 -> 250 -> 500 -> 1000 -> 2500 -> 5000 -> 10000)"
STAGES=(100 250 500 1000 2500 5000 10000)
LAST_PASS_USERS=0
for U in "${STAGES[@]}"; do
  if [[ "${U}" -gt "${MAX_USERS}" ]]; then
    log "Reached configured --max-users=${MAX_USERS}; stopping progression."
    break
  fi
  SPAWN=$(( U / 10 ))
  if [[ "${SPAWN}" -lt 10 ]]; then SPAWN=10; fi
  if [[ "${SPAWN}" -gt 200 ]]; then SPAWN=200; fi
  PROFILE="moderate"
  CONFIRM_FLAG="false"
  if [[ "${U}" -ge 1000 ]]; then
    PROFILE="stress"
    CONFIRM_FLAG="true"
  fi
  log "Running distributed Locust ${WORKLOAD} stage: users=${U}, spawn_rate=${SPAWN}/s, duration=${STAGE_DURATION}, workers=${LOCUST_WORKERS}"
  snapshot_infra "pre_u${U}"
  docker compose -f docker-compose.yml -f "${OVERRIDE_FILE}" -f loadtest/locust/docker-compose.locust.yml \
    --profile loadtest rm -sf locust-master locust-worker >/dev/null 2>&1 || true
  # Capture active in-flight resource snapshot mid-stage (CPU, RAM, PgBouncer pools, Redis ops)
  (
    sleep 20
    snapshot_infra "mid_u${U}"
  ) &
  MID_PID=$!
  if ! LOADTEST_ENV=local \
       ALLOWED_LOCAL_HOSTS=nginx,api \
       LOCUST_HOST=http://nginx:80 \
       LOADTEST_PROFILE="${PROFILE}" \
       LOADTEST_WORKLOAD="${WORKLOAD}" \
       CONFIRM_STAGING_STRESS="${CONFIRM_FLAG}" \
       LOCUST_WORKERS="${LOCUST_WORKERS}" \
       LOCUST_USERS="${U}" \
       LOCUST_SPAWN_RATE="${SPAWN}" \
       LOCUST_RUN_TIME="${STAGE_DURATION}" \
       ANON_INCLUDE_HEALTH=false \
       TEST_USER_BEARER_TOKEN="${TEST_USER_BEARER_TOKEN}" \
       TEST_API_KEY_READ="${TEST_API_KEY_READ}" \
       TEST_API_KEY_WRITE="${TEST_API_KEY_WRITE}" \
       TEST_API_KEY_LIMITED="${TEST_API_KEY_LIMITED}" \
       docker compose -f docker-compose.yml -f "${OVERRIDE_FILE}" -f loadtest/locust/docker-compose.locust.yml \
         --profile loadtest up --scale locust-worker="${LOCUST_WORKERS}" --abort-on-container-exit --exit-code-from locust-master \
         locust-master locust-worker; then
    kill "${MID_PID}" 2>/dev/null || true
    wait "${MID_PID}" 2>/dev/null || true
    log "STOPPING PROGRESSION: stage users=${U} returned FAIL/non-zero exit code."
    snapshot_infra "fail_u${U}"
    break
  fi
  kill "${MID_PID}" 2>/dev/null || true
  wait "${MID_PID}" 2>/dev/null || true
  snapshot_infra "post_u${U}"
  LAST_PASS_USERS="${U}"
done

if [[ "${SKIP_SOAK}" == "false" && "${LAST_PASS_USERS}" -ge 100 ]]; then
  SOAK_USERS=$(( LAST_PASS_USERS / 2 ))
  if [[ "${SOAK_USERS}" -lt 100 ]]; then SOAK_USERS=100; fi
  if [[ "${SOAK_USERS}" -gt 500 ]]; then SOAK_USERS=500; fi
  for SDUR in "${SOAK_5M_DURATION}" "${SOAK_15M_DURATION}" "${SOAK_30M_DURATION}"; do
    log "Running distributed soak test: users=${SOAK_USERS}, duration=${SDUR} (sampling every 15s)"
    snapshot_infra "pre_soak_${SDUR}"
    (
      tick=0
      while true; do
        sleep 15
        tick=$(( tick + 15 ))
        snapshot_infra "soak_${SDUR}_t${tick}s"
      done
    ) &
    SAMPLER_PID=$!
    LOADTEST_ENV=local \
    ALLOWED_LOCAL_HOSTS=nginx,api \
    LOCUST_HOST=http://nginx:80 \
    LOADTEST_PROFILE=soak \
    LOADTEST_WORKLOAD=mixed \
    CONFIRM_STAGING_STRESS=true \
    LOCUST_WORKERS="${LOCUST_WORKERS}" \
    LOCUST_USERS="${SOAK_USERS}" \
    LOCUST_SPAWN_RATE=20 \
    LOCUST_RUN_TIME="${SDUR}" \
    ANON_INCLUDE_HEALTH=false \
    TEST_USER_BEARER_TOKEN="${TEST_USER_BEARER_TOKEN}" \
    TEST_API_KEY_READ="${TEST_API_KEY_READ}" \
    TEST_API_KEY_WRITE="${TEST_API_KEY_WRITE}" \
    TEST_API_KEY_LIMITED="${TEST_API_KEY_LIMITED}" \
    docker compose -f docker-compose.yml -f "${OVERRIDE_FILE}" -f loadtest/locust/docker-compose.locust.yml \
      --profile loadtest up --scale locust-worker="${LOCUST_WORKERS}" --abort-on-container-exit --exit-code-from locust-master \
      locust-master locust-worker || { kill "${SAMPLER_PID}" 2>/dev/null || true; wait "${SAMPLER_PID}" 2>/dev/null || true; break; }
    kill "${SAMPLER_PID}" 2>/dev/null || true
    wait "${SAMPLER_PID}" 2>/dev/null || true
    snapshot_infra "post_soak_${SDUR}"
  done
else
  log "Skipping 5m/15m/30m soak tests (SKIP_SOAK=${SKIP_SOAK}, LAST_PASS_USERS=${LAST_PASS_USERS})."
fi

log "Phase 11 validation complete. Last passing stage: ${LAST_PASS_USERS} VUs. Restoring default Nginx/rate-limit config."
NGINX_CONFIG="./nginx/nginx.conf" docker compose -f docker-compose.yml up -d api nginx
log "Raw artifacts saved under ${RAW_DIR}"

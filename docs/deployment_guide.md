# Deployment Guide (Local, Docker Compose & Cloud)

## 1. Local Development (SQLite WAL + `memory://` Fallback)

```powershell
cd backend
.\.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env
# Set DATABASE_URL=sqlite+aiosqlite:///./dev.db, REDIS_URL=memory://, ANALYTICS_BACKEND=outbox
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000 --backlog 4096
```

## 2. Production-Style Docker Compose (PostgreSQL 16 + PgBouncer + Redis 7 Cache & Streams + Workers + Nginx + Prometheus + Grafana)

> **Environment Note:** Docker Desktop / WSL2 is not installed on the current audit workstation, so the Compose stack below has been authored and statically reviewed but **not** started on this host.

```bash
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export JWT_SECRET_KEY="$(openssl rand -hex 32)"
export ANALYTICS_IP_HASH_SALT="$(openssl rand -hex 24)"
export GRAFANA_ADMIN_PASSWORD="$(openssl rand -hex 16)"

docker compose up --build -d
docker compose ps
curl -sf http://localhost:8000/health/ready | python3 -m json.tool
```

Endpoints exposed:
- API & redirects (via Nginx): `http://localhost:8000`
- OpenAPI docs: `http://localhost:8000/docs`
- Prometheus: `http://localhost:9090` (alerts from `monitoring/alerts.yml`)
- Grafana: `http://localhost:3001` (dashboard JSON in `monitoring/grafana/dashboards/url_shortener.json`)

## 3. Running Dedicated Workers

- Analytics stream/outbox consumer: `python -m app.workers.analytics_worker`
- Expiration & outbox retention worker: `python -m app.workers.cleanup_worker`

## 4. Cloud Deployment Checklist (Not Yet Deployed)

- Managed PostgreSQL 16 + PgBouncer (or RDS Proxy) + read replica (`READ_DATABASE_URL`).
- Two isolated Redis 7 instances (or clusters): cache (`allkeys-lru`) and Streams (`noeviction`, AOF `everysec` + replica).
- Run `alembic upgrade head` as a single pre-deploy migration job (never concurrently across all API pods).
- Enforce TLS termination at the load balancer (`X-Forwarded-Proto: https`) so `HSTS` is attached.
- Set `TRUST_PROXY_HEADERS=true` **only** behind a trusted proxy that overwrites `X-Forwarded-For`.

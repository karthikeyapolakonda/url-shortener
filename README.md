# Stub — a URL shortener (FastAPI + Next.js)

A small, complete URL shortener: a FastAPI backend that creates and resolves
short links, and a Next.js frontend for using it. Both halves are fully
working and have been run end-to-end (not just sketched).

```
url-shortener/
├── backend/                  FastAPI service
│   └── app/
│       ├── main.py           app factory, CORS, route registration
│       ├── config.py         env-driven settings (pydantic-settings)
│       ├── database.py       SQLAlchemy engine/session
│       ├── models.py         Link ORM model
│       ├── schemas.py        Pydantic request/response models + validation
│       ├── crud.py           business logic (the only layer that touches the DB)
│       ├── utils.py          short-code generation
│       └── routers/
│           ├── links.py      /api/links — create, list, stats, delete
│           └── redirect.py   /{short_code} — the actual redirect, registered last
└── frontend/                 Next.js 16 (App Router) + Tailwind
    ├── app/page.tsx           the shortener UI
    ├── lib/api.ts             typed fetch client for the backend
    └── lib/format.ts          relative-time / URL display helpers
```

## How it works

1. **Create**: the frontend `POST`s a URL to `/api/links`. The backend either
   generates a random 7-character code or uses a custom alias you supply,
   checks it's unique, stores it, and returns the short link.
2. **Resolve**: anyone who opens `http://your-domain/{code}` hits the
   catch-all `GET /{short_code}` route, which looks the code up, increments
   its click counter, and issues a 307 redirect to the original URL.
3. **Inspect**: `GET /api/links/{code}` returns the current click count and
   metadata without redirecting — that's what the frontend uses to show
   stats, and what the "recent tickets" list rehydrates from on page load.

The route ordering matters: `/api/links`, `/health`, `/docs` etc. are all
registered *before* the catch-all `/{short_code}` route, so a short code can
never accidentally shadow a real API path. Reserved words (`api`, `docs`,
`health`, ...) are also rejected as custom aliases for the same reason.

## Design decisions worth knowing about

- **SQLite by default, swappable**: `DATABASE_URL` is the only thing that
  changes to move to Postgres/MySQL — the ORM layer doesn't know or care.
  Schema is created with `Base.metadata.create_all` for zero-setup local
  dev; a real deployment should switch to Alembic migrations.
- **Random codes are cryptographically generated** (`secrets.choice`), not
  a counter or hash, so codes aren't guessable or enumerable.
- **Clicks are tracked synchronously** on the redirect path for simplicity.
  At real scale you'd push click events to a queue and increment
  asynchronously so the redirect itself never waits on a write.
- **No auth**: anyone can create or delete any link. That's fine for a demo
  or an internal tool; a public-facing product would add accounts and scope
  links (and rate-limit `/api/links`) to their owner.
- **History is client-side only**: the frontend remembers which codes *this
  browser* created in `localStorage` and re-fetches their live stats on
  load. There's no server-side "list all my links" concept without auth.

## Running it locally

### Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

API docs are auto-generated at `http://localhost:8000/docs`.

### Frontend

```bash
cd frontend
npm install
cp .env.local.example .env.local
npm run dev
```

Open `http://localhost:3000`. It talks to the backend at the URL in
`NEXT_PUBLIC_API_URL` (defaults to `http://localhost:8000`).

## API reference

| Method | Path                  | Description                                  |
|--------|-----------------------|-----------------------------------------------|
| POST   | `/api/links`           | Create a short link                          |
| GET    | `/api/links`           | List links (`?skip=&limit=`), newest first   |
| GET    | `/api/links/{code}`    | Get a link's metadata + click count          |
| DELETE | `/api/links/{code}`    | Delete a link                                |
| GET    | `/{code}`              | Redirect to the original URL (307)           |
| GET    | `/health`              | Liveness check                               |

**POST `/api/links` body:**
```json
{
  "url": "https://example.com/some/very/long/path",
  "custom_code": "my-alias",       // optional, 3-32 chars, letters/digits/-/_
  "expires_in_days": 30            // optional
}
```

**Response (also the shape of every item in `GET /api/links`):**
```json
{
  "short_code": "4EFOR2n",
  "short_url": "http://localhost:8000/4EFOR2n",
  "original_url": "https://example.com/some/very/long/path",
  "created_at": "2026-06-29T05:25:05",
  "expires_at": null,
  "clicks": 0,
  "is_active": true
}
```

Errors follow FastAPI's normal shape (`{"detail": "..."}`): `409` for a
taken custom code, `422` for an invalid URL or malformed alias, `404` for
an unknown code.

## Taking this further

- Add auth (e.g. JWT or session cookies) and scope links to an owner
- Move click tracking off the request path with a queue (Redis/SQS) for scale
- Put Redis in front of code → URL lookups; redirects are the hottest path
- Rate-limit `POST /api/links` to stop abuse
- Alembic migrations instead of `create_all`
- QR codes per short link, and per-link analytics (referrers, geo, UA)

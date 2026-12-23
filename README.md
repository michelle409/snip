# Snip — Multi-tenant Team Link Shortener

A SaaS URL shortener where companies sign up by email domain, organize links in workspaces, control access with four roles, and track every click. Built with FastAPI, PostgreSQL, Redis, RabbitMQ, and Next.js.


## Features

**Authentication**
- Admin sign-up with email domain isolation (public domains blocked)
- Email OTP verification (6-digit, bcrypt-hashed, 10-min expiry, 5-attempt lockout)
- Password login with OTP-based two-step verification
- Magic-link invites (single-use, 24h/48h/7d expiry, resend/revoke)
- Forgot password via OTP or admin-sent magic link
- Google OAuth 2.0 with PKCE (OIDC ID token verification, JWKS)
- JWT access tokens (HS256, 30-min expiry)

**Multi-tenancy and RBAC**
- Companies isolated by email domain (one tenant per domain)
- Four company-level roles: Admin, Coordinator, Member, Viewer
- Two workspace-level roles: Member, Viewer
- Company admins get implicit coordinator access in all workspaces
- RBAC enforced at three layers: UI hides actions, API returns 403, DB scopes queries by tenant

**Workspaces and links**
- Coordinators create workspaces and manage people
- Short link creation with auto-generated 6-char base36 codes or custom aliases
- Destination URL editable anytime (short code never changes, QR stays valid)
- Soft delete with 30-day auto-purge via delayed RabbitMQ message (deleted links return 410 Gone)
- Per-link sharing with individual Viewers (Option B, with expiry)

**Redirect (the hot path)**
- Public redirect: `GET /{code}` returns 302 with no login required
- Redis cache lookup via atomic Lua script (HGETALL + dual rate limit in one call)
- Click recording via RabbitMQ queue (response sent before INSERT)
- Per-IP and per-link rate limiting (INCR + EXPIRE, returns 429 with Retry-After)
- Preview page on `/{code}+`
- 404 for unknown codes, 410 Gone for trashed links

**Message queues (RabbitMQ)**
- 3 exchanges: `snip.clicks` (direct), `snip.events` (topic), `snip.delay` (direct, TTL-based)
- 6 workers: click writer, report builder, notification writer, email sender, audit logger, trash eraser
- Idempotent consumers via `processed_events` table (`INSERT ON CONFLICT DO NOTHING`)
- Persistent messages with UUID-based event envelope (`event_id`, `type`, `occurred_at`, `payload`)
- Priority queues for email (OTP at priority 9, digests at priority 1)
- Email retry with exponential backoff (+10s, +1m, +10m) via TTL retry queues, then DLQ after attempt 4
- Delayed trash erasure: 30-day TTL dead-lettering from `snip.delay` to `trash.erase`
- Topic pub/sub: one `link.shared` event fans out to email, notification, and audit queues

**Reports**
- Async report generation via RabbitMQ (`POST /reports` returns 202)
- Background worker aggregates click data per link with date range filtering
- CSV report with download endpoint, auto-expires after 7 days (410 Gone after expiry)
- Retry failed reports (`POST /reports/{id}/retry`)

**Notifications**
- In-app notification feed with unread indicators
- Preference matrix: per-event-type toggle for in-app and email channels
- Mark all as read

**Idempotency**
- `Idempotency-Key` header on `POST /links` and `POST /reports`
- Same key within 24h returns cached response (status + body)

**QR codes**
- QR encodes the short link, not the destination (so printed QR codes survive URL changes)
- Download as PNG, copy link

**Analytics**
- Click tracking: timestamp, referrer, device, hashed IP
- Click stats per link (by day, referrer, device)

## Architecture

```mermaid
graph TB
    subgraph Client
        Browser[Browser]
        Visitor[Visitor / QR scan]
    end

    subgraph Frontend
        Next[Next.js :3000]
    end

    subgraph Backend
        API[FastAPI :8000]
        Workers[6 Workers]
    end

    subgraph Messaging
        RMQ[RabbitMQ :5672<br/>3 exchanges, 8+ queues]
    end

    subgraph Data
        PG[(PostgreSQL<br/>snip_db)]
        Redis[(Redis<br/>cache + rate limit)]
    end

    subgraph External
        Google[Google OIDC]
        Mail[Mailpit :1025 / :8025]
        MinIO[MinIO :9000<br/>QR storage]
    end

    Browser -->|/api/* proxy| Next
    Next -->|HTTP| API
    Visitor -->|GET /code → 302| API

    API -->|publish| RMQ
    RMQ -->|consume| Workers
    Workers -->|write| PG
    Workers -->|send| Mail

    API -->|async SQLAlchemy| PG
    API -->|aioredis + Lua| Redis
    API -->|OIDC + PKCE| Google
    API -->|SMTP| Mail
    API -->|S3 SDK| MinIO
```

**How the layers map to code:**

| Layer | Directory | Responsibility |
|-------|-----------|----------------|
| Routes | `app/api/v1/endpoints/` | Request validation, HTTP responses |
| Services | `app/services/` | Business logic (cache, OTP, email, QR, rate limiting, RabbitMQ) |
| Workers | `app/workers/` | Queue consumers (clicks, reports, email, notifications, audit, trash) |
| Models | `app/models/` | SQLAlchemy ORM (16 models, 17 tables) |
| Schemas | `app/schemas/` | Pydantic request/response validation |
| Core | `app/core/` | Config, security (JWT, bcrypt), permissions, dependencies, idempotency |
| Database | `app/database/` | Async engine, session factory |
| Migrations | `app/alembic/` | Schema version history |

## Flows

### Sign-up and OTP verification

```mermaid
sequenceDiagram
    participant U as User
    participant API as FastAPI
    participant DB as PostgreSQL
    participant OTP as OTP Service
    participant Mail as Mailpit

    U->>API: POST /signup {email, domain, password}
    API->>DB: Check domain not taken
    API->>DB: INSERT tenant (flush, not commit)
    API->>DB: INSERT user (role=admin, status=pending)
    API->>DB: COMMIT (both in one transaction)
    API->>OTP: generate 6-digit code
    OTP->>DB: INSERT otp row (bcrypt-hashed)
    OTP->>Mail: Send verification email
    API-->>U: 200 "check your email"

    U->>API: POST /signup/verify-otp {email, code}
    API->>DB: SELECT user by email
    API->>OTP: verify code (check expiry, attempts, bcrypt)
    OTP->>DB: DELETE otp row (single-use)
    API->>DB: UPDATE user status = active
    API->>API: create JWT (user_id, tenant_id, role)
    API-->>U: 200 {token}
```

### Login

```mermaid
sequenceDiagram
    participant U as User
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Mail as Mailpit

    U->>API: POST /login {email, password}
    API->>DB: SELECT user by email
    API->>API: bcrypt verify password
    API->>API: check user.status == active
    API->>DB: INSERT otp (purpose=login)
    API->>Mail: Send login code
    API-->>U: 200 "code sent"

    U->>API: POST /login/verify-otp {email, code}
    API->>DB: verify OTP (expiry, attempts, bcrypt)
    API->>API: create JWT
    API-->>U: 200 {token, role, must_set_password}
```

### Redirect with queue-based click recording

```mermaid
sequenceDiagram
    participant V as Visitor
    participant API as FastAPI
    participant R as Redis
    participant RMQ as RabbitMQ
    participant W as Click Writer

    V->>API: GET /diwali-mix
    API->>R: EVALSHA redirect.lua<br/>(HGETALL + rate limit check)

    alt Link not found
        R-->>API: not_found
        API-->>V: 404
    else Link in trash
        R-->>API: gone (deleted flag)
        API-->>V: 410 Gone
    else Rate limited
        R-->>API: rate_limited
        API-->>V: 429 + Retry-After
    else Allowed
        R-->>API: {destination_url, link_id}
        API->>RMQ: publish click to snip.clicks
        API-->>V: 302 Location: destination_url
        Note right of API: Response sent BEFORE click INSERT
        RMQ->>W: deliver from clicks.write queue
        W->>W: idempotency check (processed_events)
        W-->>DB: INSERT click row
    end
```

### Link create (dual write + event fan-out)

```mermaid
sequenceDiagram
    participant U as User
    participant API as FastAPI
    participant DB as PostgreSQL
    participant R as Redis
    participant RMQ as RabbitMQ

    U->>API: POST /workspaces/{id}/links {destination_url}
    API->>API: check RBAC (member+ in workspace)
    API->>API: check Idempotency-Key (if present)
    API->>API: generate 6-char base36 code
    API->>DB: INSERT link row
    API->>DB: COMMIT
    API->>R: HSET link:{code} (destination, preview, rate limits)
    Note right of R: Dual write: Postgres first, then Redis cache
    API->>RMQ: publish link.created to snip.events (topic)
    RMQ-->>Audit: audit.write queue
    API-->>U: 201 {link}
```

### Report generation (async via queue)

```mermaid
sequenceDiagram
    participant U as User
    participant API as FastAPI
    participant DB as PostgreSQL
    participant RMQ as RabbitMQ
    participant W as Report Builder

    U->>API: POST /reports {workspace_id, date_range, format}
    API->>DB: INSERT report (status=pending)
    API->>RMQ: publish to reports.build queue
    API-->>U: 202 {report_id, status: pending}

    RMQ->>W: deliver message
    W->>DB: aggregate clicks by link in date range
    W->>W: generate CSV
    W->>DB: UPDATE report (status=done, file_url, expires_at)

    U->>API: GET /reports/{id}/download
    API->>DB: check status=done and not expired
    API-->>U: 200 CSV file
```

### Google OAuth (PKCE)

```mermaid
sequenceDiagram
    participant U as Browser
    participant FE as Next.js
    participant API as FastAPI
    participant G as Google

    U->>FE: Click "Sign in with Google"
    FE->>FE: Generate code_verifier + code_challenge (S256)
    FE->>FE: Generate state + nonce, store in httpOnly cookies
    FE->>G: Redirect to Google authorize (with code_challenge)
    G-->>U: Google consent screen
    U->>G: Approve
    G-->>API: Redirect to /auth/google/callback?code=...
    API->>G: Exchange code + code_verifier for tokens
    G-->>API: ID token (JWT)
    API->>API: Verify ID token (JWKS, nonce, audience)
    API->>DB: SELECT user by email
    alt No account
        API-->>FE: Redirect with error
    else Account found
        API->>API: Create JWT
        API-->>FE: Redirect with token
        FE->>FE: Store token, redirect to dashboard
    end
```

## RabbitMQ topology

```
snip.clicks (direct exchange)
  └── clicks.write ──► click_writer (prefetch 200)

snip.events (topic exchange)
  ├── link.shared ──► email.send (priority queue, max 10)
  ├── link.shared ──► notify.inapp ──► notification_worker
  ├── *.* ──────────► audit.write ──► audit_worker
  └── user.invited ─► email.send

snip.delay (direct exchange, x-message-ttl: 30 days)
  └── (dead letter) ──► trash.erase ──► erase_worker

reports.build (default exchange, direct routing)
  └── report_builder

email retry chain:
  email.retry.10s → (10s TTL) → email.send
  email.retry.1m  → (1m TTL)  → email.send
  email.retry.10m → (10m TTL) → email.send
  attempt 4+ → email.dlq (dead letter queue)
```

## Data model

**17 tables** in three groups — 16 with an ORM class in `app/models/`, plus `processed_events`, which exists only as a migration because the workers insert into it with raw SQL for `ON CONFLICT DO NOTHING`.

**Hierarchy:** `tenants` → `users` + `workspaces` → `workspace_memberships` → `links` → `clicks` + `link_shares`

**Auth machinery:** `otps`, `magic_link_tokens`, `audit_log`

**Queue infrastructure:** `processed_events`, `reports`, `notifications`, `notification_prefs`, `email_log`, `idempotency_keys`, `event_log`

See [`schema_design.md`](schema_design.md) for the full schema with constraints and design rationale.

### Permission matrix

| Action | Admin | Coordinator | Member | Viewer |
|--------|-------|-------------|--------|--------|
| Invite / disable users, change company role | ✓ | — | — | — |
| Create workspace | ✓ | ✓ | — | — |
| Add / remove people in a workspace | ✓ | ✓ (own workspaces) | — | — |
| See links in a workspace | ✓ | ✓ | ✓ (member of it) | ✓ (member of it) |
| Create link | ✓ | ✓ | ✓ | — |
| Edit / delete link | ✓ | ✓ any in workspace | Own links only | — |
| Share one link with a Viewer (Option B) | ✓ | ✓ | Own links only | — |
| Restore from Trash | ✓ | ✓ | Own links only | — |
| See click stats / export CSV | ✓ | ✓ | ✓ | ✓ |
| Generate reports (background) | ✓ | ✓ any workspace | ✓ workspaces they're in | ✓ what they can see |
| Notifications and preferences | ✓ | ✓ | ✓ | ✓ |
| Email log, retry failed emails | ✓ | — | — | — |

> **Note:** Admins get implicit coordinator access in every workspace (enforced in `permissions.require_workspace_access`). RBAC is enforced at three layers: UI hides actions → API returns 403 → DB queries scope by tenant.

## Tech stack

| Component | Technology |
|-----------|-----------|
| Backend | Python 3.12, FastAPI, Uvicorn |
| Database | PostgreSQL 16, async SQLAlchemy 2.0, Alembic |
| Cache | Redis 7, aioredis, Lua scripting |
| Message queue | RabbitMQ 3.13, aio-pika |
| Frontend | Next.js 16, React, Tailwind CSS v4, Framer Motion |
| Auth | JWT (python-jose), bcrypt (passlib), Google OIDC + PKCE |
| QR codes | qrcode + Pillow, MinIO (S3-compatible storage) |
| Email | Mailpit (dev), SMTP |
| Load testing | hey (Go), custom Python asyncio script |

## Getting started

### Prerequisites

- Python 3.12+
- Node.js 20+
- PostgreSQL 16+
- Redis 7+
- RabbitMQ 3.13+
- Mailpit (for dev email)
- MinIO (for QR storage)

### Backend

```bash
cd application
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# start postgres, redis, and rabbitmq, then:
alembic upgrade head

# set environment variables
export SECRET_KEY="your-secret-key"
export GOOGLE_CLIENT_ID="your-google-client-id"
export GOOGLE_CLIENT_SECRET="your-google-client-secret"
export GOOGLE_REDIRECT_URI="http://localhost:8000/auth/google/callback"

uvicorn app.main:app --reload --port 8000
```

API docs at [http://localhost:8000/docs](http://localhost:8000/docs)

### Workers

Each worker runs as a separate process:

```bash
python -m app.workers.click_writer
python -m app.workers.report_builder
python -m app.workers.email_worker
python -m app.workers.notification_worker
python -m app.workers.audit_worker
python -m app.workers.erase_worker
```

### Frontend

```bash
cd snip-frontend
npm install
npm run dev
```

App at [http://localhost:3000](http://localhost:3000)

### Mailpit (dev email)

```bash
mailpit
```

Mailpit UI at [http://localhost:8025](http://localhost:8025)

## Project layout

```
application/
├── app/
│   ├── main.py                          # FastAPI app, CORS, router registration
│   ├── api/v1/endpoints/
│   │   ├── auth.py                      # signup, login, OTP verify, password reset
│   │   ├── google_oauth.py              # Google OIDC + PKCE callback
│   │   ├── links.py                     # CRUD + dual write + idempotency
│   │   ├── redirects.py                 # GET /{code} hot path + publish to queue
│   │   ├── workspaces.py                # workspace CRUD
│   │   ├── users.py                     # admin user management
│   │   ├── invites.py                   # magic-link invites + event publish
│   │   ├── sharing.py                   # per-link Viewer sharing + event publish
│   │   ├── analytics.py                 # click stats
│   │   ├── qr_codes.py                  # QR generation
│   │   ├── reports.py                   # POST /reports (202) + download + retry
│   │   ├── notifications.py             # feed, mark read, preferences
│   │   └── admin_emails.py              # admin-only email log + retry
│   ├── core/
│   │   ├── config.py                    # DB URL, secrets, rate limits, TRASH_TTL_MS
│   │   ├── security.py                  # JWT, bcrypt, magic link tokens
│   │   ├── dependencies.py              # get_current_user (JWT decode + DB check)
│   │   ├── permissions.py               # RBAC enforcement
│   │   └── idempotency.py               # Idempotency-Key header dependency
│   ├── models/                          # 16 SQLAlchemy models
│   ├── schemas/                         # Pydantic request/response models
│   ├── services/
│   │   ├── cache.py                     # Redis dual-write (cache_link, check_and_redirect)
│   │   ├── redirect.lua                 # Atomic Lua: HGETALL + rate limit in one call
│   │   ├── rabbitmq.py                  # RabbitMQ connection, topology, publish helpers
│   │   ├── otp_service.py               # OTP generate + verify (routes via email queue)
│   │   ├── email_service.py             # HTML email rendering + SMTP
│   │   ├── qr_service.py                # QR code generation
│   │   └── rate_limit_service.py        # rate limit helpers
│   ├── workers/
│   │   ├── click_writer.py              # clicks.write consumer (prefetch 200, idempotent)
│   │   ├── report_builder.py            # reports.build consumer (CSV generation)
│   │   ├── email_worker.py              # email.send consumer (priority, retry, .invalid rejection)
│   │   ├── notification_worker.py       # notify.inapp consumer
│   │   ├── audit_worker.py              # audit.write consumer
│   │   └── erase_worker.py              # trash.erase consumer (checks restore before delete)
│   ├── database/
│   │   └── session.py                   # async engine, session factory, get_db
│   └── alembic/                         # migration versions
├── tests/
│   └── test_module4.py                  # 11 integration tests for AC14-AC24
├── schema_design.md                     # full schema docs with rationale
├── MODULE4_LAB_REPORT.md                # lab report with measured results
├── load_test.py                         # async load testing script
└── alembic.ini

snip-frontend/
├── app/
│   ├── layout.tsx                       # root layout
│   ├── globals.css                      # design tokens (DM Sans, indigo theme)
│   ├── login/page.tsx
│   ├── signup/page.tsx
│   ├── auth/google/callback/page.tsx    # OAuth callback handler
│   └── dashboard/
│       ├── DashboardShell.tsx            # shared dashboard shell component
│       ├── layout.tsx                   # sidebar + RBAC nav filtering
│       ├── page.tsx                     # workspaces list
│       ├── invite/page.tsx              # admin-only invite form
│       ├── users/page.tsx               # admin-only user management
│       ├── shared/page.tsx              # "shared with me" view
│       ├── reports/page.tsx             # report generation + download
│       ├── notifications/page.tsx       # notification feed + preferences
│       ├── admin/emails/page.tsx        # admin-only email log + retry
│       └── w/[workspaceId]/
│           ├── links/page.tsx           # link list + create
│           ├── trash/page.tsx           # soft-deleted links
│           └── people/page.tsx          # workspace members
├── lib/api.ts                           # API client, token management
└── package.json
```

## Load test results

| Concurrency | Req/sec | p95 latency |
|-------------|---------|-------------|
| 10 | 1,907 | 7.8 ms |
| 50 | 2,751 | 24.9 ms |
| 200 | 4,322 | 47.9 ms |
| 1,000 | 3,109 | 597.6 ms |

Breaking point at 1,000 concurrent users. 4 Uvicorn workers, async SQLAlchemy + Redis Lua script, queue-based click writes.

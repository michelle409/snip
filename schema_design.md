# Schema Design — Snip URL Shortener

## Overview
**17 tables** in four groups:

- **Hierarchy** (the product's spine): tenants → users + workspaces → workspace_memberships → links → clicks + link_shares
- **Auth machinery** (hangs off users): otps, magic_link_tokens, audit_log
- **Queue infrastructure** (Module 4): processed_events, reports, notifications, notification_prefs, email_log, idempotency_keys, event_log

16 of these have an ORM class in `app/models/`. The 17th, `processed_events`, exists only as an Alembic migration — the workers insert into it with raw SQL so they can use `ON CONFLICT DO NOTHING`.

Two-level RBAC: company role on `users` (admin/coordinator/member/viewer), workspace role on `workspace_memberships` (member/viewer).

---

## 1. tenants
One row per company. The email domain is how we identify which company someone belongs to.

| column       | type      | constraints             |
|--------------|-----------|-------------------------|
| id           | integer   | primary key             |
| name         | text      | not null                |
| email_domain | text      | not null, unique        |
| created_at   | timestamptz | default now()         |

**Why:**
- `email_domain` is UNIQUE because when someone signs up with `priya@acme.in`, the backend looks up `SELECT * FROM tenants WHERE email_domain = 'acme.in'`. If two companies could register the same domain, the query would return multiple rows and we wouldn't know which tenant to assign the user to.
- Public email domains (gmail.com, yahoo.com, etc.) are blocked at the application level in `auth.py` to prevent anyone from "owning" Gmail as a company.
- **Naming history:** this table was originally called `workspaces`. It was renamed in migration `c8131cbb32a1_tenant_and_workspace_split` once it became clear the PRD uses "workspace" for a group *inside* a company, not the company itself.

---

## 2. users
One row per person who can log into the system. Belongs to exactly one tenant.

| column                   | type      | constraints                                    |
|--------------------------|-----------|------------------------------------------------|
| id                       | integer   | primary key                                    |
| tenant_id                | integer   | not null, FK references tenants(id)            |
| full_name                | text      | not null                                       |
| email                    | text      | not null                                       |
| password_hash            | text      | not null                                       |
| role                     | text      | not null (admin/coordinator/member/viewer)     |
| status                   | text      | not null, default 'pending'                    |
| must_set_password        | boolean   | not null, default true                         |
| temp_password_expires_at | timestamptz | nullable                                     |
| last_login_at            | timestamptz | nullable                                     |
| created_at               | timestamptz | default now()                                |

**Why:**
- `tenant_id` is the multi-tenant isolation mechanism. Every query is scoped by tenant_id so Company A's admin can never see Company B's data.
- `role` is the company-level role. Admin can invite/disable users. Coordinator can create workspaces and manage people in them. Member can create and edit their own links. Viewer is read-only.
- `status` controls login access. Login checks `if status != "active": return 403`. Disabling a user also takes effect immediately on existing tokens, because `get_current_user` re-reads this row on every request.
- `password_hash` uses bcrypt via passlib. The salt is embedded in the hash output, so no separate salt column is needed.

**Known issues:**
- `email` has no UNIQUE constraint. Every lookup uses `scalar_one_or_none()`, which raises `MultipleResultsFound` if two users in different tenants share an address. Should be unique on `(tenant_id, email)` with tenant-scoped lookups.
- `status` is free text with no CHECK constraint, and three different values appear in the codebase: the model default is `'pending'`, signup writes `'pending_verification'`, and login compares against `'active'`. Should be a Postgres enum.

---

## 3. workspaces
Groups links by team or campaign. Belongs to a tenant.

| column      | type      | constraints                         |
|-------------|-----------|-------------------------------------|
| id          | integer   | primary key                         |
| tenant_id   | integer   | not null, FK references tenants(id) |
| name        | text      | not null                            |
| description | text      | nullable                            |
| created_by  | integer   | not null, FK references users(id)   |
| created_at  | timestamptz | default now()                     |

**Why:**
- A company can have many workspaces (e.g. "Diwali Campaign 2026", "Store Locator", "Newsletter"). Each workspace has its own set of links and people.
- Only coordinators (or admins, implicitly) can create workspaces.

---

## 4. workspace_memberships
Junction table connecting users to workspaces, with a workspace-level role.

| column         | type      | constraints                            |
|----------------|-----------|----------------------------------------|
| id             | integer   | primary key                            |
| workspace_id   | integer   | not null, FK references workspaces(id) |
| user_id        | integer   | not null, FK references users(id)      |
| workspace_role | text      | not null (member/viewer)               |
| created_at     | timestamptz | default now()                        |

**Why:**
- This is the second level of RBAC. A user has a company role (on users) AND a workspace role (here). They're independent.
- Company admins and coordinators get implicit coordinator access in any workspace without a membership row. Handled in `permissions.require_workspace_access`, which checks `current_user["role"] in COMPANY_ADMIN_ROLES` first and returns early.
- The workspace_role is simpler than the company role: just member (can create/edit own links) or viewer (read-only).

---

## 5. links
The core product table. Each row is one short link.

| column          | type      | constraints                            |
|-----------------|-----------|----------------------------------------|
| id              | integer   | primary key                            |
| workspace_id    | integer   | not null, FK references workspaces(id) |
| code            | text      | not null, unique, indexed              |
| destination_url | text      | not null                               |
| title           | text      | nullable                               |
| owner_id        | integer   | not null, FK references users(id)      |
| created_at      | timestamptz | default now()                        |
| deleted_at      | timestamptz | nullable (soft delete)               |

**Why:**
- `code` is UNIQUE and indexed because the redirect route looks up by code. On the hot path Redis answers first, so this index serves cache misses, the preview page, and the collision check in `create_link`. Codes are 6 characters of base36 (lowercase + digits), generated with `secrets.choice` — about 2.17 billion combinations.
- `deleted_at` is the soft-delete mechanism. NULL means active, a timestamp means trashed. It carries two facts in one column — whether and when — which the 30-day purge needs. The redirect Lua script checks the `deleted: "1"` flag in Redis and returns 410 Gone.
- `owner_id` tracks ownership. Members can only edit/delete their own links; coordinators can edit any link in their workspace. Enforced by `can_edit()` in `links.py`.
- **No `short_url` column.** The public URL is computed as `BASE_URL + "/" + code` at response time. Storing it would be a transitive dependency on `code` and would break on any domain change.
- **No `click_count` column.** Counts come from `COUNT(*)` on `clicks`. A stored counter would be derivable data that drifts.

---

## 6. clicks
Append-only table. One row per redirect (click/tap/scan). Never updated.

| column   | type      | constraints                        |
|----------|-----------|------------------------------------|
| id       | integer   | primary key                        |
| link_id  | integer   | not null, FK references links(id)  |
| at       | timestamptz | default now()                    |
| referrer | text      | nullable                           |
| device   | text      | nullable                           |
| ip_hash  | text      | nullable                           |

**Why:**
- `ip_hash` stores a SHA-256 hash of the IP address, not the raw IP, for privacy. Unique-visitor counts still work; the table holds no personal data.
- **Written only by `click_writer`, never by the API.** The redirect publishes a message to RabbitMQ and returns 302 immediately; the worker consumes and inserts. This replaced the earlier `asyncio.create_task` fire-and-forget approach, which lost clicks if the process died.
- This table grows fastest. **Missing index:** `clicks.link_id` has a foreign key but no explicit index, and Postgres does not index FK columns automatically. Every click count and report aggregation filters on it.

---

## 7. link_shares
Tracks per-link sharing with individual viewers (Option B sharing).

| column      | type      | constraints                       |
|-------------|-----------|-----------------------------------|
| id          | integer   | primary key                       |
| link_id     | integer   | not null, FK references links(id) |
| user_id     | integer   | not null, FK references users(id) |
| shared_by   | integer   | not null, FK references users(id) |
| expires_at  | timestamptz | nullable                        |
| created_at  | timestamptz | default now()                   |

**Why:**
- There are two ways a Viewer can see a link: Option A (added to the workspace, sees everything) or Option B (shared a single link, sees only that link).
- Two separate FKs to `users`: `user_id` is the recipient, `shared_by` is who shared it.
- `expires_at` defaults to 30 days; NULL means never expires. The read policy in `require_link_read_access` checks: is the user a workspace member OR do they have an unexpired share?

---

## 8. otps
Stores email verification codes for signup, login, and password reset.

| column     | type      | constraints                       |
|------------|-----------|-----------------------------------|
| id         | integer   | primary key                       |
| user_id    | integer   | not null, FK references users(id) |
| purpose    | text      | not null                          |
| code_hash  | text      | not null                          |
| attempts   | integer   | not null, default 0               |
| expires_at | timestamp | not null (naive)                  |
| created_at | timestamp | default now() (naive)             |

**Why:**
- `code_hash` stores the OTP bcrypt-hashed, same as passwords. Even if the DB leaks, live codes can't be reversed.
- `purpose` (signup_verification/login/password_reset) lets one table serve all three flows without collisions.
- `attempts` tracks wrong guesses. After 5 failures the endpoint returns 429. The increment is committed *before* the exception is raised, otherwise it would roll back and the lockout would never trigger.
- `expires_at` is utcnow() + 10 minutes. The row is deleted on successful verification, which is what makes an OTP single-use.
- Codes are generated with `secrets.randbelow(900000) + 100000` — a cryptographic RNG, guaranteeing exactly six digits.

---

## 9. magic_link_tokens
Stores invite links and password reset magic links. Single-use.

| column     | type      | constraints                       |
|------------|-----------|-----------------------------------|
| id         | integer   | primary key                       |
| user_id    | integer   | not null, FK references users(id) |
| purpose    | text      | not null                          |
| token_hash | text      | not null                          |
| used       | boolean   | not null, default false           |
| expires_at | timestamp | not null (naive)                  |
| created_at | timestamp | default now() (naive)             |

**Why:**
- `token_hash` stores only the hash. The raw token (32 bytes from `secrets.token_urlsafe`) is sent in the email link.
- `used` ensures single-use. Once accepted, the token can't be replayed.
- Invite links expire in 24h/48h/7 days (chosen by the admin). Password reset links expire in 30 minutes.

---

## 10. audit_log
Append-only log of admin actions for traceability.

| column         | type      | constraints                         |
|----------------|-----------|-------------------------------------|
| id             | integer   | primary key                         |
| tenant_id      | integer   | not null, FK references tenants(id) |
| actor_user_id  | integer   | not null, FK references users(id)   |
| target_user_id | integer   | not null, FK references users(id)   |
| action         | text      | not null                            |
| reason         | text      | nullable                            |
| created_at     | timestamptz | default now()                     |

**Why:**
- Two FKs to `users`: who performed the action and who it was performed on. Records invite, disable, role change and similar sensitive actions.
- Scoped by `tenant_id` so audit trails never cross companies.
- Append-only: rows are never updated or deleted.

---

## 11. processed_events
The idempotency ledger. Every worker writes here before doing any work.

| column       | type      | constraints                      |
|--------------|-----------|----------------------------------|
| consumer     | text      | **composite primary key**        |
| event_id     | text      | **composite primary key**        |
| processed_at | timestamp | default now()                    |

**Why:**
- **No ORM model.** Workers insert with raw SQL so they can use `INSERT ... ON CONFLICT DO NOTHING` and test `rowcount`. If 0 rows were inserted, this event was already handled — skip. If 1, claim it and do the work.
- The composite key `(consumer, event_id)` is the whole design: the same event can be processed once by `click_writer` and once by `audit_worker`, but neither can process it twice.
- The claim and the work commit in **one transaction**. Committing the claim separately would mean a crash mid-work marks the event done while the work never happened.
- **Caveat:** because there is no model, this table is absent from `Base.metadata`, so `alembic revision --autogenerate` would propose dropping it.

---

## 12. reports
Async report generation (AC17/AC18).

| column       | type      | constraints                            |
|--------------|-----------|----------------------------------------|
| id           | integer   | primary key                            |
| company_id   | integer   | not null, FK references tenants(id)    |
| requested_by | integer   | not null, FK references users(id)      |
| workspace_id | integer   | not null, FK references workspaces(id) |
| date_range   | text      | not null                               |
| format       | text      | not null, default 'pdf'                |
| status       | text      | not null, default 'queued'             |
| progress     | float     | nullable (0.0–1.0)                     |
| file_url     | text      | nullable                               |
| error        | text      | nullable                               |
| expires_at   | timestamp | nullable (naive)                       |
| event_id     | text      | nullable                               |
| attempt      | integer   | nullable, default 1                    |
| created_at   | timestamp | default now() (naive)                  |

**Why:**
- `status` moves `queued → running → ready` (or `failed`). `POST /reports` returns **202 Accepted**, not 200, because the work has not happened yet.
- `event_id` links the row to its RabbitMQ message, so a stuck report can be traced back to the queue.
- `expires_at` is set to now + 7 days by the worker. Download returns **410 Gone** past that — the file existed and was deliberately retired, so 404 would be wrong.
- **1NF violation:** `date_range` stores two dates in one string (`"2026-12-01,2026-12-18"`). It should be `start_date` and `end_date` columns. This directly caused a `timestamp with time zone >= character varying` error, because the worker had to split and parse the string before comparing against `clicks.at`.

---

## 13. notifications
In-app notification feed (AC19).

| column     | type      | constraints                       |
|------------|-----------|-----------------------------------|
| id         | integer   | primary key                       |
| user_id    | integer   | not null, FK references users(id) |
| type       | text      | not null                          |
| title      | text      | not null                          |
| body       | text      | nullable                          |
| link       | text      | nullable                          |
| read_at    | timestamp | nullable                          |
| created_at | timestamp | default now()                     |

**Why:**
- `read_at` as a nullable timestamp rather than an `is_read` boolean, for the same reason as `deleted_at`: one column carries both whether and when.
- Written by `notification_worker` consuming the `notify.inapp` queue.

---

## 14. notification_prefs
Per-user, per-event-type delivery preferences (AC19).

| column     | type    | constraints               |
|------------|---------|---------------------------|
| user_id    | integer | **composite primary key**, FK references users(id) |
| event_type | text    | **composite primary key** |
| in_app     | boolean | not null, default true    |
| email      | boolean | not null, default true    |

**Why:**
- Composite key `(user_id, event_type)` — exactly one row per user per event type, enforced by the database rather than by application logic.
- No surrogate `id`, because the natural key already uniquely identifies the row.
- Rows are created lazily on first change (`PUT /notifications/prefs` upserts). An absent row means defaults apply.

---

## 15. email_log
Record of every email the system attempted to send (AC20).

| column        | type      | constraints              |
|---------------|-----------|--------------------------|
| id            | integer   | primary key              |
| event_id      | text      | not null                 |
| to            | text      | not null                 |
| template      | text      | not null                 |
| priority      | integer   | default 1                |
| attempt       | integer   | default 1                |
| last_response | text      | nullable                 |
| next_try_at   | timestamp | nullable                 |
| status        | text      | default 'queued'         |
| sent_at       | timestamp | nullable                 |
| created_at    | timestamp | default now()            |

**Why:**
- `email_worker` guards on `status == 'sent'` rather than `processed_events`, because a retry deliberately reuses the same `event_id` — a `processed_events` check would block every retry as a duplicate.
- `attempt` drives the retry ladder: +10s, +1m, +10m, then DLQ at attempt 4.
- `priority` records the queue priority used; OTP emails go at 9, everything else at 1.
- **Known security issue:** this table has **no `tenant_id` column**, and `GET /admin/emails` applies no tenant filter. Any company's admin can therefore see every company's email log, recipient addresses included. The fix is to add `tenant_id`, populate it at publish time, and filter on it.

---

## 16. idempotency_keys
Request-level idempotency for POST endpoints (AC23).

| column        | type  | constraints               |
|---------------|-------|---------------------------|
| key           | text  | **composite primary key** |
| user_id       | integer | **composite primary key** |
| endpoint      | text  | **composite primary key** |
| response_body | jsonb | nullable                  |
| created_at    | timestamp | default now()         |

**Why:**
- Composite key `(key, user_id, endpoint)` so two different users can send the same key value without colliding, and the same key on `/links` and `/reports` stays separate.
- Written with raw SQL and `ON CONFLICT DO NOTHING`: two concurrent requests with the same key both try to insert, one wins, the other is silently ignored rather than crashing on a unique violation.
- `response_body` is JSONB — a deliberate 1NF exception. It stores an opaque cached HTTP response that is never queried by its internal fields.
- The 24-hour TTL is enforced at read time by a `created_at >=` filter, not by deletion. **Caveat:** the table grows unbounded without a cleanup job.

---

## 17. event_log
Audit trail of every event published to the `snip.events` exchange (AC19).

| column       | type    | constraints        |
|--------------|---------|--------------------|
| id           | integer | primary key        |
| event_id     | text    | not null, unique   |
| event_type   | text    | not null           |
| actor_id     | integer | nullable           |
| workspace_id | integer | nullable           |
| payload      | jsonb   | nullable           |
| created_at   | timestamp | default now()    |

**Why:**
- Written by `audit_worker`, which consumes `audit.write` — a queue bound to `snip.events` with routing key `#`, matching **every** event. New event types are logged automatically with no change to the worker.
- `payload` is JSONB because an audit log must accept heterogeneous event shapes. Structuring it would require a column per event type.

---

## Normalization

### 1NF — atomic values, no repeating groups
All 17 tables have a primary key and hold one value per cell. No arrays, no comma-separated lists, no `tag1`/`tag2`/`tag3` columns.

**One genuine violation:** `reports.date_range` stores `"2026-12-01,2026-12-18"` — two values in one column. It should be two date columns, and the workaround (splitting and parsing in the worker) caused a real type-comparison bug.

**Two deliberate exceptions:** `idempotency_keys.response_body` and `event_log.payload` are JSONB. The test for whether JSONB is acceptable is whether the application ever filters or joins on fields inside it. It does not — these are opaque blobs read as a whole. Normalising them would mean a table per response shape or per event type.

### 2NF — no partial dependency on part of a composite key
2NF can only be violated when the primary key has more than one column. **14 of 17 tables use a single-column `id`, so they satisfy 2NF trivially.**

The three composite-key tables all pass:

| Table | Composite PK | Non-key columns | Verdict |
|-------|--------------|-----------------|---------|
| `notification_prefs` | (user_id, event_type) | in_app, email | Pass — user alone doesn't determine `in_app`, nor does event_type alone |
| `processed_events` | (consumer, event_id) | processed_at | Pass — processing time depends on both |
| `idempotency_keys` | (key, user_id, endpoint) | response_body, created_at | Pass — the cached response depends on all three |

### 3NF — no transitive dependency
No non-key column is derivable from another non-key column.

- `users` does not store `tenant_name`. That would be transitive through `tenant_id`; to get the name you join to `tenants`.
- `links` does not store `short_url`. It is computed as `BASE_URL + "/" + code` at response time. Storing it would duplicate `code` and hardcode the domain into every row — moving from `localhost:8000` to a real domain would invalidate every stored value.
- `links` does not store `click_count`. It comes from `COUNT(*)` on `clicks`. A stored counter is the classic 3NF violation: derivable from another table, and it drifts the moment a write fails.
- `reports.status`, `progress` and `file_url` are independent state, not derived from each other.

### Deliberate denormalization
Normalization is a default, not a law. Two places where it was broken on purpose:

1. **The Redis cache duplicates `links` entirely.** `cache_link()` writes `link_id`, `destination_url`, `deleted` and `preview` into a Redis hash on every create, update, delete and restore. This is intentional duplication so the redirect hot path never touches Postgres. Postgres remains the source of truth, and the write order (Postgres commit first, then Redis) means a Redis failure leaves a real link that is merely uncached, rather than a cache entry pointing at a link that does not exist.

2. **The JSONB payload columns**, as described under 1NF.

Two things that look like denormalization but are not: `reports.date_range` (a mistake, not a choice) and `email_log` having no `tenant_id` (a bug, not a choice).

### Indexes

| Index | Table | Reason |
|-------|-------|--------|
| `code` unique + indexed | links | Every cache-miss redirect, preview and collision check looks up by code |
| `email_domain` unique | tenants | One domain, one company — enforced by the database, not just by the signup check |
| primary keys | all | Indexed automatically by Postgres |

**Missing index:** `clicks.link_id`. Postgres does not index foreign-key columns automatically, and every click count and report aggregation filters on it. With 7,003 click rows on a single link in load testing, this is the highest-value index the schema lacks.

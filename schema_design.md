# Schema Design — Snip URL Shortener

## Overview
10 tables in two groups:
- **Hierarchy** (the product's spine): tenants > users + workspaces > workspace_memberships > links > clicks + link_shares
- **Auth machinery** (hangs off users): otps, magic_link_tokens, audit_logs

Two-level RBAC: company role on users table (admin/coordinator/member/viewer), workspace role on workspace_memberships table (member/viewer).

---

## 1. tenants
One row per company. The email domain is how we identify which company someone belongs to.

| column       | type      | constraints             |
|--------------|-----------|-------------------------|
| id           | integer   | primary key             |
| name         | text      | not null                |
| email_domain | text      | not null, unique        |
| created_at   | timestamp | not null, default now() |

**Why:**
- `email_domain` is UNIQUE because when someone signs up with `priya@acme.in`, the backend looks up `SELECT * FROM tenants WHERE email_domain = 'acme.in'`. If two companies could register the same domain, the query would return multiple rows and we wouldn't know which tenant to assign the user to.
- Public email domains (gmail.com, yahoo.com, etc.) are blocked at the application level to prevent anyone from "owning" Gmail as a company.

---

## 2. users
One row per person who can log into the system. Belongs to exactly one tenant.

| column            | type      | constraints                                      |
|-------------------|-----------|--------------------------------------------------|
| id                | integer   | primary key                                      |
| tenant_id         | integer   | not null, FK references tenants(id)              |
| full_name         | text      | not null                                         |
| email             | text      | not null                                         |
| password_hash     | text      | not null                                         |
| role              | text      | not null (admin/coordinator/member/viewer)        |
| status            | text      | not null (pending_verification/active/disabled)   |
| must_set_password | boolean   | not null, default false                          |
| created_at        | timestamp | not null, default now()                          |

**Why:**
- `tenant_id` is the multi-tenant isolation mechanism. Every query is scoped by tenant_id so Company A's admin can never see Company B's data.
- `role` is the company-level role. Admin can invite/disable users. Coordinator can create workspaces and manage people in them. Member can create and edit their own links. Viewer is read-only.
- `status` controls login access. `pending_verification` means the user signed up but hasn't verified their email OTP yet. Login checks `if status != "active": return 403`.
- `password_hash` uses bcrypt via passlib. The salt is embedded in the hash output, so no separate salt column is needed.
- **Known issue:** `email` has no UNIQUE constraint in the model. If two users in different tenants share an email, `scalar_one_or_none()` in login would raise `MultipleResultsFound`.

---

## 3. workspaces
Groups links by team or campaign. Belongs to a tenant.

| column     | type      | constraints                         |
|------------|-----------|-------------------------------------|
| id         | integer   | primary key                         |
| tenant_id  | integer   | not null, FK references tenants(id) |
| name       | text      | not null                            |
| created_at | timestamp | not null, default now()             |

**Why:**
- A company can have many workspaces (e.g. "Diwali Campaign 2026", "Store Locator", "Newsletter"). Each workspace has its own set of links and people.
- Only coordinators (or admins, implicitly) can create workspaces.

---

## 4. workspace_memberships
Junction table connecting users to workspaces, with a workspace-level role.

| column         | type      | constraints                            |
|----------------|-----------|----------------------------------------|
| id             | integer   | primary key                            |
| user_id        | integer   | not null, FK references users(id)      |
| workspace_id   | integer   | not null, FK references workspaces(id) |
| workspace_role | text      | not null (member/viewer)               |
| created_at     | timestamp | not null, default now()                |

**Why:**
- This is the second level of RBAC. A user has a company role (on users table) AND a workspace role (here). They're independent.
- Company admins get implicit coordinator access in any workspace without needing a membership row. This is handled in `permissions.require_workspace_access` which checks `current_user["role"] in COMPANY_ADMIN_ROLES` first and returns early.
- The workspace_role is simpler than the company role: just member (can create/edit own links) or viewer (read-only).

---

## 5. links
The core product table. Each row is one short link.

| column          | type      | constraints                            |
|-----------------|-----------|----------------------------------------|
| id              | integer   | primary key                            |
| workspace_id    | integer   | not null, FK references workspaces(id) |
| created_by      | integer   | not null, FK references users(id)      |
| code            | text      | not null, unique, indexed              |
| destination_url | text      | not null                               |
| preview         | text      | nullable                               |
| link_rate_limit | integer   | nullable                               |
| ip_rate_limit   | integer   | nullable                               |
| deleted_at      | timestamp | nullable (soft delete)                 |
| created_at      | timestamp | not null, default now()                |

**Why:**
- `code` is UNIQUE and indexed because the redirect route does `SELECT ... WHERE code = ?` on every single click. The unique index makes this an O(log n) lookup.
- `deleted_at` is the soft-delete mechanism. NULL means active, a timestamp means trashed. The redirect Lua script checks for the `deleted: "1"` flag in Redis and returns 410 Gone. After 30 days, the cleanup script permanently deletes the row.
- `created_by` tracks ownership. Members can only edit/delete their own links. Coordinators can edit any link in their workspace.

---

## 6. clicks
Append-only table. One row per redirect (click/tap/scan). Never updated or deleted.

| column   | type      | constraints                        |
|----------|-----------|------------------------------------|
| id       | integer   | primary key                        |
| link_id  | integer   | not null, FK references links(id)  |
| at       | timestamp | not null                           |
| referrer | text      | nullable                           |
| device   | text      | nullable                           |
| ip_hash  | text      | nullable                           |

**Why:**
- `ip_hash` stores a hashed version of the IP address, not the raw IP, for privacy.
- This table is append-only: no updates, no deletes. The click INSERT is done as a fire-and-forget async task (`asyncio.create_task`) so the 302 redirect response is sent before the INSERT completes.
- This is the table that grows fastest. Under load, it's the main source of dead tuples and WAL writes.

---

## 7. link_shares
Tracks per-link sharing with individual viewers (Option B sharing).

| column             | type      | constraints                       |
|--------------------|-----------|-----------------------------------|
| id                 | integer   | primary key                       |
| link_id            | integer   | not null, FK references links(id) |
| shared_with_user_id| integer   | not null, FK references users(id) |
| expires_at         | timestamp | nullable                          |
| created_at         | timestamp | not null, default now()           |

**Why:**
- There are two ways a Viewer can see a link: Option A (added to the workspace, sees everything) or Option B (shared a single link, sees only that link's stats).
- `expires_at` defaults to 30 days. After expiry, the Viewer loses access. The read policy checks: is the user a workspace member OR do they have an unexpired share?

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
| expires_at | timestamp | not null                          |
| created_at | timestamp | not null, default now()           |

**Why:**
- `code_hash` stores the OTP bcrypt-hashed, same as passwords. Even if the DB is leaked, live codes can't be reversed.
- `purpose` column (signup_verification/login/password_reset) lets one table serve all three flows without collisions.
- `attempts` tracks wrong guesses. After 5 failed attempts, the endpoint returns 429 to prevent brute-forcing (6 digits = 1 million combinations).
- `expires_at` is set to utcnow() + 10 minutes. The OTP is single-use and deleted after successful verification.

---

## 9. magic_link_tokens
Stores invite links and password reset magic links. Single-use.

| column     | type      | constraints                       |
|------------|-----------|-----------------------------------|
| id         | integer   | primary key                       |
| user_id    | integer   | not null, FK references users(id) |
| token_hash | text      | not null                          |
| purpose    | text      | not null                          |
| used       | boolean   | not null, default false           |
| expires_at | timestamp | not null                          |
| created_at | timestamp | not null, default now()           |

**Why:**
- `token_hash` stores only the hash, not the raw token. The raw token is sent in the email link. When the user clicks it, we hash the submitted token and compare against token_hash.
- `used` ensures single-use. Once clicked, the token can't be reused.
- Resending an invite creates a new token and invalidates the old one.
- Invite links expire in 24h/48h/7 days (chosen by the admin). Password reset links expire in 30 minutes.

---

## 10. audit_logs
Append-only log of admin actions for traceability.

| column     | type      | constraints                       |
|------------|-----------|-----------------------------------|
| id         | integer   | primary key                       |
| user_id    | integer   | not null, FK references users(id) |
| action     | text      | not null                          |
| details    | text      | nullable                          |
| created_at | timestamp | not null, default now()           |

**Why:**
- Records every sensitive action (invite, disable, role change, link deletion) so there's a trail of who did what.
- Append-only: rows are never updated or deleted.

---

## Normalization

**1NF:** Every column holds a single atomic value. No arrays, no comma-separated lists, no nested objects. Each cell is one piece of data.

**2NF:** Every non-key column depends on the entire primary key, not just part of it. Since all tables use a single-column `id` as PK, there are no partial dependencies by definition.

**3NF:** No transitive dependencies. Example: `users.role` depends on the user, not on another non-key column. We don't store `tenant_name` in the users table (that would be transitive through tenant_id). To get the tenant name, you join through tenant_id.

**Potential denormalization:** The `code` column on `links` could technically be derived, but it's stored for performance since it's looked up on every redirect. This is intentional denormalization for the hot path.

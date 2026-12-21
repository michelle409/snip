# Schema Design — Auth / Multi-tenant SaaS

## TABLES: 
## 1. workspaces

| column       | type      | constraints              |
|--------------|-----------|---------------------------|
| id           | integer   | primary key               |
| name         | text      | not null                  |
| email_domain | text      | not null, unique          |
| created_at   | timestamp | not null, default now()   |

**Why:**
- `id`: this is the primary key, meaning it is the unique identifier the database uses to find this exact row. Every other table (users, audit_log) stores this id as a foreign key (workspace_id) so we always know which company a given row belongs to. Without this, there's no way to link a user back to their company.
- `email_domain`: this has to be unique because of how login works. When someone signs in with `priya@acme.in`, the backend runs something like `SELECT * FROM workspaces WHERE email_domain = 'acme.in'` to figure out which workspace she belongs to. If the UNIQUE constraint didn't exist, two different companies could register the same domain, and that query would return 2 rows instead of 1, so the system wouldn't know which workspace to log her into. The UNIQUE constraint makes the database itself guarantee that can never happen, instead of relying on application code to check it.


## 2. users
Stores one row per person who can log into a workspace. Scoped to a single workspace via workspace_id.

| column                    | type      | constraints                                    |
|---------------------------|-----------|-------------------------------------------------|
| id                        | integer   | primary key                                      |
| workspace_id              | integer   | not null, foreign key references workspaces(id)  |
| full_name                 | text      | not null                                         |
| email                     | text      | not null                                         |
| password_hash             | text      | not null                                         |
| role                      | text (enum: admin, coordinator, member, viewer)        | not null|
| status                    | text (enum: active, pending, temp_password_expired, disabled)    | not null |
| must_set_password         | boolean   | not null, default true                           |
| temp_password_expires_at  | timestamp | nullable                                         |
| created_at                | timestamp | not null, default now()                          |
| last_login_at | timestamp | nullable |
**Why:**
- `id`: primary key, unique row identifier, same reason as workspaces.
- `workspace_id`: this is the multi-tenant isolation mechanism. Once we know which workspace a logged-in user belongs to (from the JWT after login), every query on this table gets scoped by WHERE workspace_id = X. So Acme Retail's admin can never see or edit a user that belongs to a different company's workspace, even by accident. This is different from the UNIQUE constraint on workspaces.email_domain, that one stops two companies from registering the same domain, this one stops one company's admin from touching another company's data once already inside the app.
- `last_login_at`: records the most recent time this user successfully logged in. Nullable because a brand new user who hasn't logged in yet has no value here. Updated every time the `/login` endpoint succeeds.
- `role` and `status` are constrained to a fixed list (ENUM or CHECK constraint) instead of plain text. This stops invalid values like a typo (`"adimn"`) from ever being inserted, the database rejects it automatically instead of relying on the application code to validate it correctly every time.


## 3. audit_log
Records every sensitive action an admin takes on a user, for traceability. Scoped to a workspace.

| column          | type      | constraints                                              |
|-----------------|-----------|-----------------------------------------------------------|
| id              | integer   | primary key                                                |
| workspace_id    | integer   | not null, foreign key references workspaces(id)            |
| actor_user_id   | integer   | not null, foreign key references users(id)                  |
| target_user_id  | integer   | not null, foreign key references users(id)                  |
| action          | text      | not null (e.g. disable_user, enable_user, reset_password)  |
| reason          | text      | nullable                                                    |
| created_at      | timestamp | not null, default now()                                    |

**Why:**
- `id`: unique row identifier, same reason as every other table.
- `workspace_id`: same isolation reasoning as before, one company's admin should never see another company's audit history.
- `actor_user_id`: the admin who performed the action. Foreign key to users, since this always refers to a real user account.
- `target_user_id`: the user the action was performed on. Needs to be a separate column from actor_user_id because they are two different people, if there was only one user_id column you couldn't tell who did the action versus who it happened to.
- `action`: generalized instead of a specific column like disabled_at, because the audit log needs to record many kinds of actions (disable, enable, reset password, etc), not just one. Could also be made an ENUM to restrict it to a known list, same reasoning as role and status.
- `reason`: nullable because not every action requires a typed reason, only disabling does per the PDF, so other actions can leave this empty.
- `created_at`: when the action happened. Generalized name instead of disabled_at, same reasoning as action.


## otps
Stores one-time 6-digit codes sent by email. Used for signup verification, email sign-in, and password reset.

| column       | type      | constraints                                              |
|--------------|-----------|-------------------------------------------------------------|
| id           | integer   | primary key                                                  |
| user_id      | integer   | not null, foreign key references users(id)                   |
| purpose      | text      | not null (e.g. signup_verification, login, password_reset)  |
| code_hash    | text      | not null                                                      |
| attempts     | integer   | not null, default 0                                           |
| expires_at   | timestamp | not null                                                      |
| created_at   | timestamp | not null, default now()                                       |

**Why:**
- `user_id`: links this code to a specific person. Foreign key, since every OTP is tied to someone's account.
- `purpose`: same generalization pattern as audit_log.action, one table covers signup verification, login, and password reset instead of 3 separate tables.
- `code_hash`: we hash the 6-digit code before storing it, same reasoning as password_hash, if the database leaks, nobody can read valid codes straight out of it.
- `attempts`: counts how many wrong guesses have been made. Your PDF says "5 wrong tries cancel the code", so this column lets you enforce that, increment on each wrong guess, reject once it hits 5.
- `expires_at`: enforces the 10-minute window. Checked the same way as JWT's exp, if now is past expires_at, reject the code.
- `created_at`: when the code was generated, mainly for audit/debugging.

## magic_link_tokens
Stores single-use tokens embedded in emailed links. Used for inviting new users and for password reset links.

| column       | type      | constraints                                              |
|--------------|-----------|-------------------------------------------------------------|
| id           | integer   | primary key                                                  |
| user_id      | integer   | not null, foreign key references users(id)                   |
| purpose      | text      | not null (e.g. invite, password_reset)                      |
| token_hash   | text      | not null                                                      |
| used         | boolean   | not null, default false                                       |
| expires_at   | timestamp | not null                                                      |
| created_at   | timestamp | not null, default now()                                       |

**Why:**
- `user_id`: which account this link belongs to.
- `purpose`: same pattern, one table for both invite links and reset links.
- `token_hash`: the actual token in the URL (like `?token=8c1f...e27a` from your PDF) is a long random string, we store only its hash, same reasoning as passwords and OTP codes, never store the raw secret.
- `used`: a magic link works exactly once. Once clicked and consumed, flip this to true, so a second click of the same link fails even before checking expiry.
- `expires_at`: enforces the 24h/48h/7d window for invites, or 30 minutes for password reset links, per your PDF.
- `created_at`: audit trail.


## API Contracts
## POST /signup
Creates a new workspace and its first admin user.

**Request body:**
```json
{
  "full_name": "string",
  "work_email": "string",
  "workspace_name": "string",
  "company_email_domain": "string",
  "password": "string"
}
```

**Response body (success):**
```json
{
  "message": "Workspace created successfully",
  "workspace_id": 1
}
```

**Status codes:**
- `201 Created`: workspace and admin user created successfully
- `409 Conflict`: company_email_domain is already registered to another workspace
- `422 Unprocessable Entity`: password doesn't meet strength requirements, or a required field is missing

**Error handling (try-catch):**
- Catch database UNIQUE constraint violation on `email_domain`, return 409 with a message like "A workspace with this domain already exists."
- Catch validation errors (missing fields, weak password), return 422 with details on what failed.


## POST /login
Authenticates an admin or user and returns a JWT.

**Request body:**
```json
{
  "email": "string",
  "password": "string"
}
```

**Response body (success):**
```json
{
  "token": "jwt-string-here",
  "role": "admin",
  "must_set_password": false
}
```

**Status codes:**
- `200 OK`: login successful, JWT returned
- `401 Unauthorized`: email not found OR password incorrect, always returns the same generic message regardless of which one it actually is, to prevent account enumeration
- `403 Forbidden`: password was correct, but account status is temp_password_expired or disabled, only reachable after password verification succeeds, so the specific reason can be safely revealed

**Working:**
1. Frontend sends email + password.
2. Backend looks up the user by email: `SELECT * FROM users WHERE email = ?`
3. Step A, password check: backend takes the plain password you typed and runs `pwd_context.verify(password, stored_hash)`. If this returns False, meaning password is wrong, stop here immediately and return the generic 401 "email or password incorrect". The function never even looks at status at this point, it just exits.
4. Step B, only reached if step A passed: now the backend checks the status column on that same user row. If status is disabled, return 403 "account disabled". If status is temp_password_expired, return 403 "temp password expired".
5. Step C, only reached if both A and B passed: now the backend creates the JWT and returns it with 200 OK.



**Error handling (try-catch):**
- Catch "user not found" and "password mismatch" together, return one generic `401` message: "Email or password is incorrect."
- Only after password verification succeeds, check `status` column: if `temp_password_expired`, return `403` with "Your temporary password has expired, contact your admin." If `disabled`, return `403` with "This account has been disabled."
- If `must_set_password` is true, response should signal the frontend to redirect to the forced password-set screen (page 9) instead of the home screen.


## POST /users
Creates a new user in the admin's workspace. Admin-only.

**Request body:**
```json
{
  "full_name": "string",
  "work_email": "string",
  "role": "coordinator | member | viewer",
  "temp_password_expiry": "24h | 48h | 7d"
}
```

**Response body (success):**
```json
{
  "message": "User added successfully",
  "user_id": 5,
  "temp_password": "shown-once-here",
  "expires_at": "2026-12-12T04:00:00Z"
}
```

**Status codes:**
- `201 Created`: user added successfully
- `401 Unauthorized`: no valid JWT provided, not logged in at all
- `403 Forbidden`: valid JWT provided, but role is not admin
- `409 Conflict`: work_email already exists in this workspace
- `422 Unprocessable Entity`: missing or invalid fields

**Protected by:** `Depends(get_current_user)` + role check inside the route, only proceeds if `current_user.role == "admin"`, otherwise returns 403 before running any user-creation logic.

**Error handling (try-catch):**
- Catch JWT missing/invalid, handled automatically by the Depends() dependency, returns 401.
- Catch role != admin, return 403 explicitly inside the route.
- Catch duplicate email within same workspace, return 409.
- Generate temp password server-side (random 16 chars per your PDF), hash it before storing in password_hash, but return the PLAIN version in the response ONLY this one time, since it can never be retrieved again afterward (hashing is one-way).


## GET /users
Lists all users belonging to the admin's workspace. Admin-only.

**Request body:** none (GET requests don't carry a body)

**Response body (success):**
```json
[
  {
    "id": 5,
    "full_name": "Priya Sharma",
    "email": "priya@acme.in",
    "role": "member",
    "status": "active",
    "last_login_at": "2026-12-10T14:30:00Z"
  }
]
```

**Status codes:**
- `200 OK`: list returned successfully
- `401 Unauthorized`: no valid JWT provided
- `403 Forbidden`: valid JWT, but role is not admin

**Protected by:** `Depends(get_current_user)`, then role check inside the route, only proceeds if `current_user.role == "admin"`.

**Scoping (critical):** query is always `SELECT * FROM users WHERE workspace_id = current_user.workspace_id`, never returns users from other workspaces, regardless of what the admin requests.

## POST /users/{id}/disable
Disables a user account. Admin-only. Requires a reason, logged to audit_log.

**Path parameter:** `id` (integer) — the target user's id

**Request body:**
```json
{
  "reason": "string"
}
```

**Response body (success):**
```json
{
  "message": "User disabled successfully"
}
```

**Status codes:**
- `200 OK`: user disabled successfully
- `401 Unauthorized`: no valid JWT provided
- `403 Forbidden`: valid JWT, but role is not admin
- `404 Not Found`: target user doesn't exist, OR exists but belongs to a different workspace (same response either way, prevents leaking which ids exist in other companies)
- `422 Unprocessable Entity`: reason field missing or empty

**Protected by:** `Depends(get_current_user)`, then role check (`current_user.role == "admin"`)

**Error handling (try-catch):**
- Catch missing/invalid JWT, handled by Depends(), returns 401.
- Catch role != admin, return 403.
- Fetch target user by id, catch `target_user is None or target_user.workspace_id != current_user.workspace_id`, return 404 for both cases identically.
- Catch missing reason field, return 422.
- On success: update target_user.status = 'disabled', insert a row into audit_log (actor_user_id = current_user.id, target_user_id = target_user.id, action = 'disable_user', reason = reason, workspace_id = current_user.workspace_id), both in one transaction so either both succeed or neither does.

## POST /users/{id}/enable
Re-enables a disabled user account. Admin-only.

**Path parameter:** `id` (integer) — the target user's id

**Request body:** none

**Response body (success):**
```json
{
  "message": "User enabled successfully"
}
```

**Status codes:**
- `200 OK`: user enabled successfully
- `401 Unauthorized`: no valid JWT provided
- `403 Forbidden`: valid JWT, but role is not admin
- `404 Not Found`: target user doesn't exist, OR belongs to a different workspace


**Working:**
1. Admin clicks "Enable" on a disabled user in the users list (page 3).
2. Frontend sends a POST request to `/users/8/enable` (id 8 is just an example, it's whichever user's row was clicked), with the admin's JWT attached in the Authorization header. No request body needed.
3. `Depends(get_current_user)` runs first, decodes the JWT, checks the signature is valid and not expired. If this fails, stop here, return 401.
4. Backend checks `current_user.role == "admin"`. If the role is anything else (coordinator, member, viewer), stop here, return 403.
5. Backend fetches the target user from the database using the id from the URL: `SELECT * FROM users WHERE id = 8`.
6. Backend checks: does this user exist at all, AND does their `workspace_id` match `current_user.workspace_id`? If either check fails, stop here, return 404 (same response for both cases, so no information leaks about users in other companies).
7. If all checks pass, backend updates that user's row: `status = 'active'`.
8. Backend inserts a new row into `audit_log`: `actor_user_id` = the admin's id, `target_user_id` = 8, `action = 'enable_user'`, `reason = null` (not needed for enable), `workspace_id` = current_user.workspace_id.
9. Steps 7 and 8 run inside one transaction, so either both succeed together or both get rolled back if something fails.
10. Backend returns `200 OK` with a success message.

**Protected by:** `Depends(get_current_user)`, then role check (`current_user.role == "admin"`)

**Error handling (try-catch):**
- Catch missing/invalid JWT, returns 401.
- Catch role != admin, return 403.
- Fetch target user, catch not found or wrong workspace, return 404.
- On success: update target_user.status = 'active', insert audit_log row (action = 'enable_user'), both in one transaction.

## POST /users/{id}/reset-password
Issues a new temporary password for a user. Admin-only. Used for "Reset password", "Resend new password", and "Issue new password" actions.

**Path parameter:** `id` (integer) — the target user's id

**Request body:** none

**Response body (success):**
```json
{
  "message": "Temporary password issued",
  "temp_password": "shown-once-here",
  "expires_at": "2026-12-12T05:00:00Z"
}
```

**Status codes:**
- `200 OK`: temp password issued successfully
- `401 Unauthorized`: no valid JWT provided
- `403 Forbidden`: valid JWT, but role is not admin
- `404 Not Found`: target user doesn't exist, OR belongs to a different workspace

**Protected by:** `Depends(get_current_user)`, then role check (`current_user.role == "admin"`)

**Error handling (try-catch):**
- Catch missing/invalid JWT, returns 401.
- Catch role != admin, return 403.
- Fetch target user, catch not found or wrong workspace, return 404.
- On success: generate a new random 16-char temp password, hash it with `pwd_context.hash()`, update `password_hash`, set `status = 'temp_password_expired'`... wait, actually set `status` to whatever represents "needs to log in with temp password", set `must_set_password = true`, set `temp_password_expires_at` to now + chosen window. Insert audit_log row (action = 'reset_password'). All in one transaction.


**working :**
1. Admin clicks "Reset password" / "Resend new password" / "Issue new password" for a user on page 3.
2. Frontend sends POST to `/users/8/reset-password`, with admin's JWT attached, no body needed.
3. `Depends(get_current_user)` verifies JWT, 401 if invalid.
4. Backend checks role == admin, 403 if not.
5. Backend fetches target user, checks exists and matches workspace_id, 404 if either fails.
6. Backend generates a new random 16-character temp password.
7. Backend hashes it with pwd_context.hash(), updates target_user.password_hash.
8. Backend sets must_set_password = true and temp_password_expires_at = now + expiry window.
9. Backend inserts audit_log row (action = 'reset_password', actor_user_id, target_user_id, workspace_id).
10. Steps 7-9 run in one transaction.
11. Backend returns 200 with the plain temp password shown ONLY this once (since only the hash is stored afterward, it can never be retrieved again).

## POST /otp/request
Generates and emails a 6-digit OTP for a given purpose (signup_verification or password_reset).

**Request body:**
```json
{
  "email": "string",
  "purpose": "signup_verification | password_reset"
}
```

**Response body (success):**
```json
{
  "message": "Code sent to your email"
}
```

**Status codes:**
- `200 OK`: code generated and emailed
- `404 Not Found`: no user with this email (only for password_reset purpose; for signup this might not apply yet depending on your flow)
- `429 Too Many Requests`: more than 3 codes requested for this user+purpose in the last hour

**Working:**
1. User submits their email (and implicitly, the purpose, based on which screen they're on).
2. Backend checks: how many otps rows exist for this user_id + purpose in the last hour? If 3 or more, return 429.
3. Backend invalidates any existing unexpired OTP for this user+purpose (deletes it, or marks it used), since "new request cancels the old one."
4. Backend generates a random 6-digit code, e.g. using Python's `secrets` module, not the regular `random` module, since `secrets` is cryptographically secure, important for anything security-related.
5. Backend hashes the code (same `pwd_context.hash()` function you already have, it works on any string, not just passwords).
6. Backend inserts a new row into otps: user_id, purpose, code_hash, expires_at = now + 10 minutes, attempts = 0.
7. Backend sends the email via SMTP, with the PLAIN code (never the hash) in the email body.
8. Backend returns 200.

## POST /otp/verify
Verifies a 6-digit OTP code for a given purpose. On success, either confirms signup verification or allows password reset to proceed.

**Request body:**
```json
{
  "email": "string",
  "purpose": "signup_verification | password_reset",
  "code": "string"
}
```

**Response body (success):**
```json
{
  "message": "Code verified",
  "reset_token": "temporary-token-if-purpose-is-password-reset"
}
```

**Status codes:**
- `200 OK`: code verified successfully
- `401 Unauthorized`: code is wrong, or doesn't exist, or already expired
- `429 Too Many Requests`: this code has already had 5 wrong attempts, it's now cancelled, request a new one

**Working:**
1. User submits their email, purpose, and the 6-digit code they received.
2. Backend fetches the most recent otps row for this user_id + purpose.
3. Check: does a row exist at all, and has expires_at not yet passed? If either fails, return 401 generic "code is invalid or expired."
4. Check: has attempts already reached 5? If so, return 429, the code is cancelled, they need to request a new one via /otp/request.
5. Backend compares the submitted code against code_hash using pwd_context.verify() (same function you use for passwords, since you hashed the OTP the same way).
6. If it doesn't match: increment attempts by 1, return 401.
7. If it matches: this code is now "used", delete this otps row (or mark it used) so it can never be reused, then proceed.
8. If purpose was signup_verification: mark the user's email as verified (you'd need an is_email_verified boolean on users, or just proceed to finish workspace creation if that's how your signup flow works).
9. If purpose was password_reset: issue a short-lived, separate token (not a full JWT, just a temporary proof that this person verified ownership of the email) that the frontend uses on the NEXT request, actually setting the new password.
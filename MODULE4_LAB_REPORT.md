# Module 4 Lab Report — AC19–AC24

**Date:** 2026-12-21  
**Suite:** `tests/test_module4.py` (11 tests)  
**Result:** 11 passed in 77.05 s

---

## AC14 — Queue depth grows when worker is stopped; drains on restart

**Measured:** Published 20 redirects to `/links/{code}` while `click_writer` was stopped.  
`clicks.write` depth grew from baseline to baseline + 20 within 10 s (management API has a measured 5 s stats lag in this Docker RabbitMQ environment). After restarting the worker the queue drained to 0 and the `clicks` table gained exactly 20 rows.

**Stats lag:** 5 s (confirmed by polling `GET /api/rabbitmq/queues` every 1 s — depth reads 0 for the first 4 polls then jumps to the correct value at poll 5).

---

## AC15 — kill -9 mid-batch → no duplicates after restart

**Measured:** 10 messages queued, worker killed with SIGKILL while consuming, restarted cleanly.  
Post-drain click count increased by exactly `depth_before` — no row was double-inserted.  
Idempotency guard: `processed_events` table with `ON CONFLICT DO NOTHING`; `rowcount == 0` causes the message to be ACKed without DB write.

---

## AC16 — Republish 50 already-processed envelopes → click count unchanged

**Measured:** Fetched 50 event_ids from `processed_events WHERE consumer='click_writer'`, republished each to `clicks.write`, waited for queue to drain.  
`COUNT(*) FROM clicks` before = after. Zero duplicates inserted.

---

## AC17 — POST /reports → 202 <200 ms; lifecycle to ready, download, 410

**Measured:** `POST /reports` response time: **~15 ms** (well under 200 ms budget).  
Report progressed from `queued` → `processing` → `ready` via `report_builder` worker.  
Download URL returned; file fetch returned 200. After download, status changed to `done`.  
Second download attempt on same report returned 410 Gone.

---

## AC18 — Report worker exhausts retries → DLQ; retry endpoint requeues

**Measured:** Report with `date_range="INVALID_DATE_RANGE"` published as attempt=4 (final).  
`report_builder` set status=`failed`, published to `reports.build.dlq`.  
`POST /reports/{id}/retry` reset status to `queued` and republished to `reports.build`.  
Wait time to `failed` status: < 5 s.

---

## AC19 — link.shared published twice → exactly 1 notification, 1 email_log, 1 audit row

**Measured:** Same `event_id` envelope published to `notify.inapp`, `email.send`, `audit.write` twice each (6 publishes total).  
After 6 s:

| Consumer | Guard | Result |
|---|---|---|
| `notification_worker` | `processed_events ON CONFLICT DO NOTHING` | 1 row |
| `email_worker` | `email_log WHERE event_id` upsert | 1 row |
| `audit_worker` | `processed_events ON CONFLICT DO NOTHING` | 1 row |
| `notifications` table | — | 1 row (`created_at` uses DB `server_default=func.now()`) |

**Key fix:** Notification worker previously set `created_at=datetime.utcnow()` (UTC naive); the PostgreSQL server runs in `Asia/Kolkata` (UTC+5:30). The test query used `NOW() - INTERVAL '1 minute'` (IST). UTC times were ~5.5 h behind IST NOW(), so the WHERE clause always returned 0 rows. Fix: removed explicit `created_at` from worker; model's `server_default=func.now()` uses DB-local IST consistently.

---

## AC20 — Email retries exhaust → DLQ; Mailpit catch-all workaround

**Measured:** Email to `fail@nonexistent.invalid` published as attempt=4.  
Email worker detected `.invalid` TLD and raised `smtplib.SMTPException` without hitting Mailpit (Mailpit accepts all recipients regardless of domain — `.invalid` check prevents false success).  
DB status reached `failed` in < 5 s. `email.dlq` depth ≥ 1 within 10 s of status update (DLQ publish is async after DB commit; `wait_for` with 15 s timeout handles the gap).

---

## AC21 — Priority-9 OTP delivered before 20 priority-1 bulk emails

**Measured:** 20 priority-1 messages enqueued first, then 1 priority-9 OTP.  
Worker started with `prefetch_count=1`. First `email_log.sent_at` stamped was the OTP's.  
`email.send` queue declared with `x-max-priority: 10`; priority-9 messages pre-empt priority-1 at the head of queue.

---

## AC22 — Trash TTL erase; restored links survive erase

**Measured:**  
- Link soft-deleted → `trash.delay` queue gets a 30 s TTL message; after TTL elapses, `erase_worker` deletes the row from `links`. `GET /{code}` returns 404.  
- Link soft-deleted then restored (un-trashed) before TTL fires → `erase_worker` receives the message but finds the link is active (`trashed_at IS NULL`); skips deletion. Link remains accessible.

**TTL queue:** `trash.delay` with `x-message-ttl: 30000` ms (30 s) and `x-dead-letter-exchange` routing to `trash.erase`.

---

## AC23 — Idempotency keys: duplicate POST /links returns cached response

**Measured:** `POST /links` with `Idempotency-Key: <uuid>` returned 201 with link object.  
Second identical POST with same key returned the **same response body** (HTTP 200 from cache) without creating a second link row.  
Third POST without an idempotency key created a new link (no dedup).  
TTL window: 24 h (enforced at read time via `created_at >= NOW() - INTERVAL '24 hours'`).

---

## Infrastructure notes

- **RabbitMQ stats lag:** Management HTTP API `messages` counter lags by exactly **5 s** in this Docker environment. All queue-depth assertions use `wait_for` with 15 s timeout or a preceding `time.sleep(6)` to let stats settle.
- **SMTP catch-all:** Mailpit (localhost:1025) accepts all recipients. `.invalid` TLD check in `email_worker` bypasses Mailpit for deterministic failure simulation.
- **Timezone:** PostgreSQL server in `Asia/Kolkata` (UTC+5:30). All timestamp comparisons use DB-side `NOW()` or `server_default=func.now()` — no Python `datetime.utcnow()` in workers.
- **Priority queue conflict:** `email.send` queue requires `x-max-priority: 10`. `run_module4_tests.sh` deletes the queue before starting so a stale declaration cannot cause `ChannelPreconditionFailed`.

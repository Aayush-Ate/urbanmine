# Security note

A review of the HTTP surface, the request shapes, the file handling and the
client, done 3 November 2026 against `main`. It lists what was wrong, what was
changed, and what is knowingly still open. Nothing here is a substitute for an
independent audit before real users put real money through it.

## Method

1. Read every route in `backend/app/main.py` and every shape in `schemas.py`.
2. Followed each user-controlled string to where it is used: a filename, a
   filesystem unlink, a price, a coordinate, a stored URL.
3. Checked what is tracked in git (secrets), and what the browser is allowed to
   load.
4. Pinned each fix with a test in `backend/tests/test_security.py`, so a later
   change that reopens one fails the suite.

## Findings

| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | High | CORS was `allow_origins=["*"]` **with** `allow_credentials=True`. That combination is rejected by browsers and, where it is accepted, lets any site call the API with the user's cookies. | **Fixed** |
| 2 | High | `image_url` / `thumb_url` were free-form strings. `DELETE /api/listings/{id}` took the last path segment of that string and passed it to an unlink, so a caller could aim a filesystem path from JSON. | **Fixed** |
| 3 | Medium | `await file.read()` buffered the entire request body before the 25MB check, so the limit was on memory after the fact, not on the read. | **Fixed** |
| 4 | Medium | No limit on `/api/analyze`, the one route that costs model time or money. One browser could queue dozens. | **Fixed** |
| 5 | Medium | No security headers: an upload opened directly by a browser could be MIME-sniffed, the API could be framed. | **Fixed** |
| 6 | Medium | Request validation was loose: negative quantity, negative price, latitude 500, any string as a condition, any string as a request status. | **Fixed** |
| 7 | Low | `bbox` could be inverted or outside the frame; the browser crops listing photos with those numbers, so the wrong object was shown. | **Fixed** |
| 8 | Low | An oversized/invalid upload returned 200 with an `error` field rather than 4xx. | **Kept** — the UI reads the field, and the test suite pins the shape; changing it would break the client contract for no security gain. |
| 9 | High | `DELETE /api/listings/{id}` and `PATCH` on listings and requests have **no authentication**. Anyone who can reach the URL can delete inventory. | **Fixed** — JWT auth and owner checks shipped 6 Dec 2026; verified in Round 2 |
| 10 | Medium | Third-party scripts load without integrity hashes: Cesium from jsDelivr, fonts from Google Fonts. A compromised CDN could run code in the page. | **Partially fixed** — Cesium 1.119.0 script + widgets CSS now carry SRI hashes; Google Fonts still external; CSP still report-only |
| 11 | Low | `?debug=1` on analyze returns internal detection state. No secrets, but it is an unbounded surface. | **Open** |
| 12 | Info | Dependency ranges are `>=`, not pinned, so builds pick up new releases unreviewed. | **Partially fixed** — `requirements-slim.txt` is fully pinned (including psycopg 3.3.11); legacy `requirements.txt` still uses ranges |

## Round 2 — 14 December 2026 (local pentest)

Auth had shipped since the November pass, so this round attacked it. Every test
ran against `localhost` with a throwaway `data.json` and `UPLOAD_DIR`. No
request went to a deployed instance.

| # | Severity | Finding | Status |
|---|---|---|---|
| 13 | Critical | `JWT_SECRET` unset meant every token was signed with a constant published in `auth.py`. A forged token opened any account and deleted another user's listing (200 on `/api/auth/me` and `DELETE`). | **Fixed** |
| 14 | High | `/api/auth/login` had no limit. 60 wrong passwords in a row, all 401, no lockout. | **Fixed** |
| 15 | High | The analyze limit was keyed on `CF-Connecting-IP` / `X-Forwarded-For`, which the caller writes. 25 analyses with a new header each time: 25 x 200, zero 429. uvicorn also rewrote the peer from `X-Forwarded-For` on localhost, so the socket fallback was forgeable too. | **Fixed** |
| 16 | Low | `POST /api/auth/register` returns 409 for an existing email, so an attacker can learn which addresses have accounts. | **Open** — the UI shows that message; a generic reply is a product decision |
| 17 | Low | Password minimum is 6 characters, and there is no reset flow and no token revocation (7-day tokens). | **Fixed** — reset flow and session revocation shipped in Round 6; minimum raised to 8 in Round 10 |

Verified as already correct: a token signed `alg=none` is rejected, writes
without a token return 401, and PATCH/DELETE on another user's listing returns
403 (no IDOR).

**Secret (`app/auth.py`).** The constant fallback is gone. Without `JWT_SECRET`
the process mints a random key and logs a warning, so tokens die on restart — a
loud reason to set the variable and no way to guess the key. `render.yaml` now
declares `JWT_SECRET` (`sync: false`, set it in the dashboard).

**Login limit (`app/main.py`).** `LOGIN_PER_5_MIN` (default 10) per address
**and** account. Another account from the same address is not affected.

**Address trust (`app/core/ratelimit.py`, `Dockerfile`).** Header trust is
opt-in via `TRUST_PROXY_HEADERS=1`; with it unset the limiter keys on the socket
peer only. Both Dockerfiles now start uvicorn with `--no-proxy-headers`, so the
peer cannot be rewritten from the header either. `render.yaml` sets
`TRUST_PROXY_HEADERS=1` because Render overwrites the header at its edge. Do not
set it on a port that is reachable without a proxy.

Tests: `backend/tests/test_hardening.py`, plus the header-trust cases in
`tests/test_proxy_ip.py`.

## Round 3 — 30 December 2026 (backend pass)

A pass over the routes, request state and storage. Every test ran against the
in-process app with a throwaway `data.json`; nothing touched the deployed
instance.

| # | Severity | Finding | Status |
|---|---|---|---|
| 18 | High | `PATCH /api/requests/{id}` let a seller flip a request accepted → declined → accepted. Each flip to accepted ran the stock deduction again: 100 units, 40 requested, ended at 20. | **Fixed** |
| 19 | Medium | `POST /api/requests` allowed requests against sold or draft listings, and a pending request could be accepted after another request had already sold the listing. | **Fixed** |
| 20 | Medium | `ListingConfirm.material` accepted any string; an unknown name was stored with the `pcs / ₹100` fallback and polluted the marketplace. | **Fixed** |
| 21 | Medium | A small compressed image could declare enormous dimensions. The 25MB body cap let it reach PIL, where decoding would allocate hundreds of MB. | **Fixed** |
| 22 | Low | `GET /uploads/{fid}` served any file in `UPLOAD_DIR` whose name had no slash and no leading dot — a stray `.txt` or dotfile was readable. | **Fixed** |
| 23 | Low | `POST /api/auth/register` had no limit; each call costs a PBKDF2 hash and adds a user. | **Fixed** |
| 24 | Low | Login returned immediately for an unknown email (no PBKDF2) and after ~100ms for a wrong password, revealing which addresses have accounts. | **Fixed** |
| 25 | Low | JSON-mode `save_db()` wrote `data.json` in place; a crash mid-write left a truncated file that `load_db()` read as empty, so the next save erased everything. | **Fixed** |
| 26 | Low | Deleting a listing left its requests behind: the buyer kept a dead outgoing request the seller could no longer open. | **Fixed** |

**Request state (`app/main.py`).** Accepted or declined is final: a PATCH with a
different status returns 409, re-sending the same status stays 200 and leaves
inventory untouched. Accepting a pending request on a listing that is no longer
active returns 409; creating a request on a sold or draft listing returns 400.
Deleting a listing removes its requests.

**Materials (`app/schemas.py`).** Listing creation and match requests accept only
catalog names from `MATERIAL_META`, matched case-insensitively and stored in
canonical spelling (`bricks` → `Bricks`).

**Images (`app/main.py`, `app/storage/store.py`).** `MAX_IMAGE_PIXELS` is 50 MP;
the dimensions are checked from the header before `verify()` decodes the pixels.
`/uploads/{fid}` matches `[A-Za-z0-9]{1,40}\.jpg` only. `save_db()` writes a temp
file next to `data.json` and swaps it in with `os.replace()`.

**Auth (`app/main.py`, `app/auth.py`).** `REGISTER_PER_5_MIN` (default 200) per
address; `login_matches()` hashes against a fixed dummy hash when the email is
unknown so the 401 timing matches a wrong password.

Tests: the new cases are in `tests/test_requests.py`, `tests/test_security.py`,
`tests/test_store.py`, `tests/test_listing_delete.py`, `tests/test_hardening.py`.

Deployment note: the limiter reads `CF-Connecting-IP` / `X-Forwarded-For` only
with `TRUST_PROXY_HEADERS=1`. `render.yaml` sets it. Set the same variable on the
Vercel backend project (its edge overwrites `X-Forwarded-For`); otherwise the
limiter keys on the proxy's socket peer and every visitor shares one bucket.

## Round 4 — 30 December 2026 (follow-up pass)

Another pass over the HTTP surface, request parsing and write paths, after the
Round 3 fixes. Same rules: in-process app, throwaway `data.json`, nothing sent to
a deployed instance.

| # | Severity | Finding | Status |
|---|---|---|---|
| 27 | Medium | FastAPI parses a multipart or JSON body **before** the route runs, so the route's own `MAX_UPLOAD_BYTES` read cap only limited what was copied, not what the server already accepted. An anonymous caller could stream a multi-gigabyte body at `/api/analyze` and have it spooled to disk. | **Fixed** — `app/core/bodycap.py` refuses an over-cap `/api` body before parsing (413); analyze gets 2x the upload cap so the route's own 200 + `error` reply still handles a merely oversized photo. |
| 28 | Medium | Every write route did `load_db()` → mutate → `save_db()` as separate steps, and FastAPI runs sync routes in parallel worker threads. Two concurrent registrations (or an accept while a request is created) loaded the same snapshot and the second save erased the first change. | **Fixed** — `store.db_lock` serialises the read-modify-write in one process. Two Postgres-backed instances still need row locks/transactions (documented, open). |
| 29 | Low | `GET /api/listings` accepted unbounded `q` and unchecked `lat`/`lng`/`max_distance_km` (`NaN`, negative radius, latitude 500). | **Fixed** — `Query` bounds; bad input is a 422. |
| 30 | Low | A failed disk write in `/api/analyze` returned 500 even though the image is also stored in Postgres. | **Fixed** — the disk is treated as a warm cache; the durable copy is enough. |
| 31 | Low | Deleting a listing checked photo reuse with a substring test, so `/uploads/xabc.jpg` kept `/uploads/abc.jpg` alive forever. | **Fixed** — file names are compared whole. |
| 32 | Low | A whitespace-only `title` or `unit` was stored as-is on a listing. | **Fixed** — trimmed, with the generated title / catalog unit as fallback. |
| 33 | Medium | Anonymous `/api/analyze` calls write a photo and thumbnail to durable storage, and nothing ever removes photos that never became a listing. | **Fixed** — Round 5 orphan sweep |
| 34 | Low | The `debug` flag on `/api/analyze` is a form field, so the Cloudflare rule matching `debug=1` in the query string does not block it. The payload is only provider/verification/site flags, but the surface is still unbounded. | **Fixed** — Round 8 made it a query parameter; the edge rule now blocks it |

**Body cap (`app/core/bodycap.py`).** Pure ASGI middleware; checks a declared
`Content-Length` before reading, and also caps a streamed (chunked) body. `/api`
JSON bodies default to 1 MB; `/api/analyze` allows 2 × `MAX_UPLOAD_BYTES` + 1 MB.
Paths outside `/api` are untouched. Pinned by `tests/test_bodycap.py`.

**Write lock (`app/storage/store.py`).** One `threading.RLock`. It covers every
route that mutates `data["listings"]`, `data["requests"]` or `data["users"]`.
Password hashing happens before the lock, so slow PBKDF2 does not block other
writes. Pinned by `TestConcurrentWrites` in `tests/test_hardening.py`.

**Query and form bounds (`app/main.py`, `app/schemas.py`).** `list_listings` query
parameters are bounded (`q` ≤ 100 chars, `max_distance_km` 0 < d ≤ 20,000 km,
lat/lng in range); `/api/analyze` form lat/lng/address are bounded too.

Tests: `tests/test_bodycap.py`, plus new cases in `tests/test_security.py`,
`tests/test_listing_delete.py`, `tests/test_hardening.py`. Suite is 136 tests.

## Round 5 — 30 December 2026 (AI path, uploads, read path)

A pass over the hosted-model path and the storage lifecycle. The same rules:
in-process app, throwaway `data.json` and temp upload dirs, nothing sent to a
deployed instance.

| # | Severity | Finding | Status |
|---|---|---|---|
| 35 | Medium | `/api/analyze` is `async` but called the blocking `urllib` model request inline, so one photo waiting on a 30 s model timeout froze every other request on that worker (health, listings, other photos). | **Fixed** — detection runs in the threadpool; the event loop stays free. |
| 36 | Medium | Uploading the same photo twice paid the hosted model twice; nothing deduplicated identical bytes. | **Fixed** — bounded in-memory LRU (`app/ai/cache.py`) keyed by model id + sha256 of the image; failures are not cached. |
| 37 | Medium | A transient 429/5xx/network blip became an immediate 503, and a naive retry would double the timeout budget. | **Fixed** — one retry for retryable statuses and network/JSON errors, sharing one overall deadline. Permanent 4xx is not retried. |
| 38 | Medium | The model's JSON was trusted for numbers: a `"nan"` or infinite quantity/confidence passed `<= 0`/`min()` and could serialize as invalid JSON. | **Fixed** — `math.isfinite` guards; bad values are dropped or fall back to the default confidence. |
| 39 | Medium | A reply with `is_construction_site: false` still returned its named materials as detections, so the UI could publish a household frame. | **Fixed** — an explicit not-a-site answer clears detections and counts them as rejected. |
| 40 | Medium | Uploads from `/api/analyze` that never became listings accumulated forever in the upload dir / Postgres. | **Fixed** — orphan sweep removes unreferenced generated images older than `ORPHAN_UPLOAD_HOURS` (default 24 h), throttled to once per `ORPHAN_PRUNE_INTERVAL_S` and run as a background task after analyze; files a listing still points at are kept. |
| 41 | Low | Every authenticated read loaded the store twice (`get_current_user`, then the route). | **Fixed** — the auth dependency stashes the snapshot on `request.state`; `/api/requests` reuses it. |
| 42 | Low | Listing `dimensions` accepted any dict, so junk keys or NaN could render as "NaN ft" on a card. | **Fixed** — schema keeps only the five known measurements, finite and positive, bounded. |

**Hosted model (`app/ai/vlm.py`, `app/ai/vision.py`).** `VLM_TIMEOUT_S` is now a
whole-call deadline shared by retries (`VLM_MAX_RETRIES`, default 1;
`VLM_RETRY_BACKOFF_S`, default 0.5). `analyze` hands detection to a worker
thread. The camera-side cache is per instance and in memory, like the rate
limiter: a restart forgets it and two instances keep separate entries.

**Uploads (`app/storage/cleanup.py`, `app/storage/store.py`).** `prune_images`
removes only generated `[A-Za-z0-9]{1,40}.jpg` names, only when older than the
cutoff and not referenced by any listing's `image_url`/`thumb_url`; Postgres
rows use the same rule. A failure in housekeeping is logged and never turns an
upload into a 500.

**Reply validation (`app/ai/vlm.py`, `app/schemas.py`).** Non-finite numbers
are dropped or defaulted; an explicit `is_construction_site: false` clears
detections; listing `dimensions` are sanitised to `length_mm`, `width_mm`,
`height_mm`, `kg`, `pieces`.

Tests: `tests/test_phase2.py`, new cases in `tests/test_vlm.py`,
`tests/test_security.py`; `tests/test_analyze.py` now uses temp upload dirs so
the sweep never touches real photos. Suite is 167 tests.

## Round 6 — 30 December 2026 (accounts, email, moderation)

Phase 3 added backend surfaces that did not exist before: profile editing,
password reset, email verification, session revocation, account deletion,
request notification emails, listing reports and admin moderation. The new
routes were reviewed as they were written; every protection below has a test in
`tests/test_accounts.py`.

| # | Severity | Finding | Status |
|---|---|---|---|
| 43 | Medium | Account recovery and verification need tokens; plaintext tokens in the store would be usable from a leaked `data.json`/DB row. | **Handled** — only SHA-256 hashes are stored; tokens are single-use, expire (`PASSWORD_RESET_TTL_MIN`, `EMAIL_VERIFY_TTL_HOURS`) and are never returned in API responses. |
| 44 | Medium | Password change or logout left old 7-day JWTs working. | **Fixed** — tokens carry a `token_version` claim; changing/resetting a password or calling `POST /api/auth/logout-all` bumps it and invalidates every earlier token. |
| 45 | Medium | A moderation role by email alone could be taken over by registering the admin address before the real owner, because registration does not require verification. | **Handled** — `ADMIN_EMAILS` only grants admin when `email_verified` is true *and* SMTP is configured; without SMTP the env list is the explicit local gate. Default (empty list) denies everyone. |
| 46 | Low | `POST /api/auth/register` and `/api/auth/forgot-password` could be used to enumerate which emails have accounts. | **Partially fixed** — register still returns 409 by UI decision (finding 16); forgot-password always answers `{"ok": true}` and now always writes the store so response timing matches unknown and known emails. |
| 47 | Low | Email actions and reports are cheap to loop: reset mails, verification resends, report rows. | **Fixed** — `EMAIL_PER_5_MIN` (default 30) per address and action, `REPORTS_PER_HOUR` (default 20) per reporter. |
| 48 | Low | Account deletion and password change are destructive; a stray request should not do them, and deletion must not leave orphan data. | **Handled** — both require the current password for change/delete; deletion removes the user's listings, their requests, and their reports inside one locked write. |
| 49 | Low | A dead or hostile SMTP server could hang or fail a sign-up/request, and header newlines could inject mail headers. | **Handled** — mail is sent as a background task with a timeout, `send_email` never raises, and `To`/`Subject`/`From` have newlines flattened. |
| 50 | Low | Verification is not enforced before listing or requesting, and there is no email-change flow. | **Open** — deliberately additive so existing accounts and the current UI keep working. |

**Account tokens (`app/auth.py`).** `set_email_token`, `token_matches`,
`clear_email_token`; kinds are `verify` and `reset`. `new_email_token()` is 32
random bytes URL-safe. Password hashing stays PBKDF2-HMAC-SHA256 (200k).

**Email (`app/core/mailer.py`, `app/core/notifications.py`).** SMTP via stdlib
`smtplib` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, optional `SMTP_USER`/
`SMTP_PASSWORD`, `SMTP_STARTTLS`, `SMTP_SSL`). Without host/from it logs the
recipient and subject only — never the body, which can carry a token.
Notifications fire for a new request (to the listing owner), an accepted or
declined request (to the buyer, with seller contact on acceptance), and account
verification/reset. Re-sending an answered request status does not re-email.

**Moderation (`backend/app/main.py`).** `POST /api/listings/{lid}/reports`
(one open report per reporter per listing, own listing refused),
`GET /api/admin/reports?status=...`, `PATCH /api/admin/reports/{rid}` with an
optional `hide_listing` that sets the listing to `draft`. `ADMIN_EMAILS` is
empty by default, so no admin exists until configured.

**Not verified here:** real SMTP delivery (the tests use a fake SMTP class, so
no mail leaves the machine), and the UI has no screens for these endpoints yet —
they are API-only by request.

Tests: `tests/test_accounts.py` (20 cases). Suite is 187 tests.

## Round 7 — 30 December 2026 (orders and UPI payments)

Phase 4 adds orders created from accepted requests, server-calculated totals in
integer paise, stock reservation/release and a UPI manual-UTR flow. The deep-link
layout and the customer-submitted UTR review lifecycle are adapted from the
open-source PayFlow gateway (MIT, Copyright (c) 2026 Pawan Kumar,
https://github.com/pawan941394/payflow-upi-payment-gateway); only the standard
NPCI `upi://pay` URI is used, so there is no new dependency and no gateway key.

| # | Severity | Finding | Status |
|---|---|---|---|
| 51 | Medium | A client-controlled amount would let a buyer pay ₹1 for a ₹28,000 lot. | **Handled** — the order API accepts no amount; `total_paise` is computed server-side from the stored listing quantity × price with `Decimal` and `ROUND_HALF_UP`. |
| 52 | Medium | Re-sending `accepted` on a request, or two concurrent accepts, could create two payable orders for one handshake. | **Handled** — an order is created only on the `pending` → `accepted` transition and keyed by `request_id`; the request's `order_id` points at it. |
| 53 | Medium | The same UPI reference (UTR) could be submitted to pay two different orders, or a second submission could overwrite the first. | **Fixed** — references are trimmed, uppercased, format-checked (6–40 alphanumerics) and unique across all orders; the same reference on the same order is an idempotent 200, a different one is 409. Rejected references are recorded and cleared for a retry. |
| 54 | Medium | An unpaid order could hold reserved stock forever, and cancel/expiry/refund could give the same quantity back twice. | **Fixed** — accepting a request takes the stock (`take_stock`); cancelling or expiring releases it once (`give_stock`), guarded by status transitions; refund restocks once only when `restock: true`. `ORDER_PAYMENT_TTL_MIN` (default 24 h) bounds the hold. |
| 55 | Medium | Order endpoints are a new IDOR surface: order IDs are short, references are private, status changes move money/stock. | **Handled** — list/detail only show orders the user bought or sold; a stranger gets 403; only the buyer can submit a payment reference; only the seller can approve, reject or refund; unauthenticated calls are 401. |
| 56 | Low | Building `upi://pay` from profile fields could smuggle extra URI parameters or a newline/space. | **Handled** — `upi_id` is regex-validated on profile update, every query field is percent-encoded, the note is truncated to 50 chars, and `tr` is the server-generated order id. |
| 57 | Medium | UPI has no server-to-server confirmation in this flow: a buyer can type any UTR and claim payment. | **Accepted, PayFlow-style** — a submitted UTR only moves the order to `payment_review`; stock stays reserved and the seller must match the credit in their own bank/UPI app before `approve-payment` marks it paid. No automatic reconciliation yet. **Open** until a PSP/webhook provider is wired in. |
| 58 | Low | Orders are kept after listing/account deletion (they are the money record), so a deleted user's id/name stays on past orders; a seller's VPA is stored on the profile. | **Documented tradeoff** — order history survives deletion on purpose; the VPA is shown only in orders to the participant buyer and in the seller's own `/api/auth/me`, never in the public profile. Both stay in the JSONB store as plain text (same as emails). |

**Orders (`app/core/orders.py`, `backend/app/main.py`).** Lifecycle:
`pending_payment` → `payment_review` (buyer submits UTR) → `paid` (seller
approves) → `refunded` (optional restock); `pending_payment` → `cancelled` or
`expired` releases the reserved stock. Every transition appends to the order's
`history`, and `GET /api/orders` / `GET /api/orders/{id}` render a `payment`
object (amount, paise, payee VPA, `upi_uri`, `ready`). Email notices go to the
seller on submission and to the buyer on approval/rejection.

**Not verified here:** no real UPI app or bank was called — tests pin the URI
format and state machine only; there is no QR image endpoint (the frontend can
encode the returned `upi_uri` later); the Payments panel was added to the
frontend afterwards and checked against a local backend.

Tests: `tests/test_orders.py` (14 cases). Suite is 201 tests.

## Round 8 — 30 December 2026 (production hardening pass)

The last backend pass closes the production-readiness items that were still
open. No new service or dependency was added, and nothing was deployed.

| # | Severity | Finding | Status |
|---|---|---|---|
| 59 | High | In Postgres mode every write did load → mutate → save on the single JSONB row from separate connections. Two instances could load the same snapshot and the second save erased the first change. | **Fixed** — `db_lock` is now a row-locked transaction (`SELECT ... FOR UPDATE`) when `DATABASE_URL` is set; every existing `with db_lock:` block loads, mutates and saves on one connection and commits at exit (rollback on error). Nested blocks reuse the transaction. JSON mode stays one process RLock. |
| 60 | Medium | Rate limits lived in process memory: a restart forgot them and N instances allowed N times the limit. | **Fixed** — `make_window` returns `DbWindow` when Postgres is configured; buckets persist in the shared state row under the same row lock, so every instance shares one limit. JSON mode keeps the in-memory `SlidingWindow`. |
| 61 | Low | The `?debug=1` edge rule matched the query string but `/api/analyze` read a form field, so the rule blocked nothing (finding 34). | **Fixed** — `debug` is now a query parameter; tests pin that the form field alone is ignored. The Cloudflare rule now matches the real surface. |
| 62 | Medium | No backup routine, no structured request log and no automated regression run; a lost row or a mystery 500 had no runbook. | **Added** — `scripts/backup.py` zips state + photos and restores with filename checks; `RequestLogMiddleware` logs method/path/status/duration with `X-Request-ID` (no bodies, query or tokens); `.github/workflows/ci.yml` runs backend tests and the frontend build; `docs/OPERATIONS.md` is the runbook. |
| 63 | Low | Operational coverage still has gaps. | **Open** — backups are scripted but not scheduled by the host; external monitoring/log shipping is not wired; the Postgres branches of the row lock and `backup.py` have not been exercised against a live Postgres in this repo (tests use a fake connection and JSON mode). |

**Writes (`app/storage/store.py`).** `_PgRowLock` keeps one connection and
one `SELECT ... FOR UPDATE` per `with db_lock:` block. `load_db()` returns the
locked snapshot inside the block and `save_db()` upserts through the same
connection; exit commits (or rolls back on an exception). State lives in a
per-context stack, so parallel worker threads never share a connection and
nested blocks do not deadlock.

**Rate limits (`app/core/ratelimit.py`).** `DbWindow` stores timestamps in
`data["rate_limits"]`; the dict is pruned past 2048 keys and old hits expire on
read. `make_window` picks it only when `store.DATABASE_URL` is set.

**Backups (`scripts/backup.py`, `docs/OPERATIONS.md`).** One zip with
`state.json` plus `uploads/[A-Za-z0-9]{1,40}.jpg`; written via temp file and
rename, optional `--keep` retention, restore refuses unsafe names. Tested for the
JSON store; the Postgres path needs a live drill.

**Logs (`app/core/reqlog.py`).** Every response carries `X-Request-ID`; setting
`LOG_LEVEL=INFO` enables one line per request. `/uploads/*` successes are
skipped to keep logs quiet. The hosted model now logs failures through
`logging` instead of `print`.

Tests: `tests/test_phase5.py` (9 cases), plus debug-query cases in
`tests/test_analyze.py`. Suite is 211 tests.

## Round 9 — 30 December 2026 (small bug pass)

A short pass over state transitions found while parking the payment UI.

| # | Severity | Finding | Status |
|---|---|---|---|
| 64 | Medium | Deleting a listing left its unpaid orders in `pending_payment`; the buyer could still submit a reference and pay for a listing that no longer existed. | **Fixed** — deleting a listing cancels its unpaid orders (the order is kept as history). |
| 65 | Medium | Deleting an account left unpaid orders on either side holding the other party's stock forever, or paying a deleted seller. | **Fixed** — deleting a user cancels their unpaid orders and returns the reserved quantity to the listing before the account's listings are removed. |
| 66 | Low | A fully accepted listing sits at quantity 0; the owner could PATCH `status: active` without a quantity and put a 0-unit lot back on the marketplace. | **Fixed** — reactivating a 0-quantity listing without sending a new quantity is a 400. |
| 67 | Info | Frontend Payments tab was built before the gateway phase; user asked to keep payments last and hide the tab for now. | **Handled** — `PaymentsPanel.jsx` and its CSS stay parked; the tab, mobile column and request shortcut buttons are removed from the visible shell until payment work resumes. |

Tests: new cases in `tests/test_orders.py`. Suite is 215 tests.


## Round 10 — 30 December 2026 (non-payment UI + small fixes)

The payments UI was dropped from the app at the user's request: the parked
Payments tab, component and CSS are removed, while the order/UPI backend from
Round 7 stays as tested API-only code.

| # | Severity | Finding | Status |
|---|---|---|---|
| 68 | Info | Payments tab was parked and uncommitted; user asked to drop it for now. | **Dropped** — visible app is back to Upload, Marketplace, Smart Match, Requests; parked frontend files removed. Backend `/api/orders` endpoints remain. |
| 69 | Medium | Backend account/trust features from Round 6 had no UI: password reset, email verification, profile edit, reporting, buyer request cancel, owner mark-sold. | **Fixed** — AuthModal gained forgot/reset flows; new ProfileModal (profile, email verify/resend, password change, logout-all, delete account) and ReportModal; Requests has two-step cancel for pending sent requests; owner listings have Mark sold. Backend gained `DELETE /api/requests/{rid}` for the buyer. |
| 70 | Low | `PATCH /api/listings/{id}` could not edit title, description or address. | **Fixed** — ListingPatch accepts those fields, trimmed and capped; blank title is 422. |
| 71 | Low | Password minimum was 6; forgot-password skipped the store write for unknown emails, leaking account existence by timing. | **Fixed** — new/changed/reset passwords need 8 characters; forgot-password always saves so the response cost matches; UI placeholder updated. |
| 72 | Low | Cesium loaded without SRI; dependencies had no vulnerability audit; psycopg was unpinned. | **Fixed** — Cesium script and widgets CSS carry SHA-384 integrity; CI runs `pip-audit` and `npm audit --omit=dev --audit-level=high`; requirements-slim fully pinned. |

**Still open:** Google Fonts remain external (no SRI), CSP stays report-only,
backups/monitoring are scripted not scheduled, live Postgres paths (row lock,
backup/restore) still need a real drill, email verification stays optional and
register still returns 409 by choice. See `docs/OPERATIONS.md` for the ops
checklist.

Tests: new cases in `tests/test_requests.py` and `tests/test_security.py`.
Suite is 219 tests.

## What changed

**CORS (`backend/app/main.py`).** Credentials off, methods and headers pinned to
what the app uses, `ALLOWED_ORIGINS` now configurable. Default stays `*` because
a phone on the LAN and a Cloudflare tunnel are real demo paths; set it to the
frontend origin when the backend is public.

**Uploads (`backend/app/main.py`).** The declared content type is checked against
`{image/jpeg, image/png, image/webp}` *before* the body is read, the read is
capped at `MAX_UPLOAD_BYTES + 1`, and Pillow still verifies the bytes are a real
image. Limits: `MAX_UPLOAD_MB` (default 25), `ANALYZE_PER_MINUTE` (default 20).

**Rate limit (`backend/app/core/ratelimit.py`).** A small in-memory sliding
window, per client, 20 analyses a minute. It is a speed bump on one instance, not
a firewall: a restart forgets the counts, and two instances count separately.

**Request shapes (`backend/app/schemas.py`).** Quantity, price, latitude,
longitude, string lengths and ratios are bounded; condition, listing status and
request status are closed sets; `image_url` and `thumb_url` must match
`^/uploads/[A-Za-z0-9]{1,40}\.jpg$`; a bbox must be four numbers inside the frame
with positive area or it becomes `None`.

**File handling (`backend/app/storage/store.py`).** `delete_image()` re-checks the
name it is given (no separators, no leading dot) instead of trusting its caller.
Two locks, because one of them is the one that runs.

**Headers (`backend/app/main.py`).** `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, a narrow
`Permissions-Policy`, and HSTS only when the request actually arrived over TLS.

## Edge protection (2026-11-07)

Cloudflare is configured for the app but **not yet in front of it**: a
`*.vercel.app` hostname cannot be proxied, so none of the edge rules are live
until a domain is added (`CLOUDFLARE.md` §0). The runbook, the exact rules and
the apply script are in [`CLOUDFLARE.md`](CLOUDFLARE.md). What changes here:

- The frontend config sends `Content-Security-Policy-Report-Only` on the next
deploy (see `frontend/vercel.json`) — it is not live until that deploy ships.
  Report-only on purpose: Cesium loads from jsDelivr and
  spawns `blob:` workers, and a wrong `script-src` white-screens the globe. Watch
  the console for violations, then rename the header to
  `Content-Security-Policy`.
- Once the domain is proxied, one edge rule caps `/api/analyze` at 30/minute per
  IP. That is the shared ceiling the in-memory window cannot give: it survives a
  Vercel restart and covers every instance, cold containers included.
- The limiter now keys on the caller, not the proxy. `client_ip()` in
  `app/core/ratelimit.py` reads `CF-Connecting-IP`, then `X-Forwarded-For`, then
  the socket peer. Before this, `request.client.host` was the Vercel edge, so the
  documented "20 analyses a minute per client" was really 20 for the whole site —
  every user sharing one bucket. Pinned by `tests/test_proxy_ip.py`.
- `PATCH`/`DELETE` are challenged for non-browser clients at the edge. That is a
  speed bump, not authentication — finding 9 still stands unchanged.
- `?debug=1` (finding 11) and `/docs` (unlisted) are blocked at the edge, so
  neither is reachable in production without a code change or a rule change.

None of this replaces the app-level limits, and none of it works until the domain
is proxied by Cloudflare — a `*.vercel.app` hostname cannot be.

## Verified in this review

- Only `backend/.env.example` and `frontend/.env.example` are tracked; the real
  `.env` files are ignored (`git check-ignore` confirms). No key is in git.
- The frontend has no `dangerouslySetInnerHTML`, no `eval`, and stores no token
  in `localStorage`. User text is rendered through React, which escapes it.
- Photos are generated names only (`uuid4().hex[:10] + ".jpg"`); a request can
  never choose one.
- Every fix above has a test; the suite was 82 tests at that pass and is 211
  today, and runs without network or model downloads.

## Not verified here

- `pip-audit` / `npm audit` against live advisory databases: not run in this
  pass, so the dependency claim is "ranges are unpinned", not "no known CVEs".
- Penetration testing, or anything against the deployed instance.
- Multi-instance behaviour: the rate limit and the JSONB store are both
  single-writer designs and are documented as such, not tested under load.

## Before a real launch

1. **Authentication.** Done in Rounds 2, 3 and 6: JWT sessions, ownership checks,
   password reset, email verification tokens, session revocation. Email
   verification is still optional before listing/requesting (finding 50).
2. **Shared rate limiting.** Done for Postgres mode in Round 8 (`DbWindow`);
   JSON mode is still per-process. A gateway/CDN rule remains the outer ceiling.
3. **SRI or self-hosting** for Cesium and the fonts; promote the report-only CSP
   (see [`CLOUDFLARE.md`](CLOUDFLARE.md)) to enforcing. **Still open.**
4. **Pinned dependencies** and a vulnerability audit in CI (`pip-audit` /
   `npm audit`). CI now runs tests and build; deps are still ranges. **Still open.**
5. **Object storage** for photos with signed URLs once volume grows, so the API
   is not the image server. **Still open.**
6. **Real tables** before heavy multi-instance write load. Round 8's row lock
   removes the lost-update race for light traffic; splitting the JSONB row into
   proper tables is still the right next step at scale.
7. **Backups and monitoring.** `scripts/backup.py` and request logs exist
   (`docs/OPERATIONS.md`); scheduling, off-site copies and alerting are host
   tasks. Run one Postgres restore drill before launch.

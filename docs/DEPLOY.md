# Host UrbanMine

| Piece | Host | Cost |
|---|---|---|
| Frontend | Vercel | free |
| Backend | Vercel Container Runtime | free on Hobby, with Active CPU limits |
| Database | Neon Postgres, Singapore | free tier |
| Photos | Postgres `BYTEA`, with disk as a cache | included |
| Vision | Hosted Gemini model (`VLM_API_KEY` / `GEMINI_API_KEY`) | key's quota |

The backend is a small Python 3.12-slim container (`backend/Dockerfile`). It does
not install torch, ultralytics, transformers or CLIP: one hosted multimodal call
reads the photo (`app/ai/vlm.py`), so the image is around 84 MB and cold starts
are quick. The old heavy path (`requirements.txt`, `Dockerfile.full`) is kept for
local weight experiments only. Reasoning is in [`DECISIONS.md`](DECISIONS.md) and
[`AI.md`](AI.md).

## 1. Database

The Neon project is `urbanmine`, in Singapore. Its pooled connection string lives
in `backend/.env`, which is gitignored. The hosted URL contains `-pooler`, so
concurrent API requests go through PgBouncer instead of opening direct Postgres
connections.

To use it locally:

```bash
cd backend
set -a; . ./.env; set +a
python -m uvicorn app.main:app --port 8000
```

`GET /api/health` should show `"store": "postgres"`.

Both tables are created on the first call:

```sql
CREATE TABLE IF NOT EXISTS urbanmine_state (
  id INTEGER PRIMARY KEY,
  data JSONB NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS urbanmine_images (
  id TEXT PRIMARY KEY,
  bytes BYTEA NOT NULL,
  content_type TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

One JSONB row holds the whole app state. In Postgres mode `with db_lock:` runs as
a row-locked transaction (`SELECT ... FOR UPDATE` on that row), so two instances
cannot silently overwrite each other, and the shared rate-limit buckets live in
the same row. The JSONB row is still the MVP shape: split listings, requests and
users into real tables when write volume or team size grows.

This is plain Postgres 17, not PostGIS. UrbanMine does distance maths in
`app/core/scoring.py` with haversine, so no spatial extension is needed. Enable
PostGIS later only if radius filtering moves into SQL.

## 2. Backend on Vercel containers

`backend/` holds the `Dockerfile` and a `vercel.json` with
`"framework": "container"`. Vercel builds the image, pushes it to its container
registry, and routes traffic to the port in `PORT`.

First time:

```bash
cd backend
vercel link --yes
vercel env add PORT production --value 7860 --no-sensitive
vercel env add DATABASE_URL production --sensitive
vercel env add JWT_SECRET production --sensitive
vercel env add VLM_API_KEY production --sensitive
# Vercel's edge overwrites X-Forwarded-For, so the app may trust it there.
vercel env add TRUST_PROXY_HEADERS production --value 1 --no-sensitive
vercel deploy --prod --yes
```

Environment variables that matter in production:

| Variable | Required | What it does |
|---|---|---|
| `DATABASE_URL` | yes | Neon pooled URL; without it the container falls back to a throwaway JSON file |
| `JWT_SECRET` | yes | Long random string; without it every process invents a key and logins die on restart |
| `VLM_API_KEY` or `GEMINI_API_KEY` | for analyze | Hosted vision model key; without it `/api/analyze` answers 503 `model: "unavailable"` |
| `VLM_MODEL` | no | Defaults to `gemini-3.5-flash-lite` |
| `TRUST_PROXY_HEADERS` | on Vercel: `1` | Lets the rate limiter read the edge-supplied client IP; never set on a directly reachable port |
| `UPLOAD_DIR` | no | Dockerfile sets `/tmp/uploads`; disk is only a cache, Postgres `BYTEA` is the durable copy |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS` | no | Password reset and verification emails; without SMTP the event is logged and skipped |
| `ADMIN_EMAILS` | no | Comma-separated emails allowed to read/resolve listing reports; empty means no admin. With SMTP set, the admin email must be verified |
| `ALLOWED_ORIGINS` | no | Defaults to `*`; the production frontend calls `/api` same-origin through its rewrite |
| `LOG_LEVEL` | no | Set `INFO` for one access-log line per request with `X-Request-ID` |
| `ANALYZE_PER_MINUTE`, `LOGIN_PER_5_MIN`, `REGISTER_PER_5_MIN`, `EMAIL_PER_5_MIN`, `REPORTS_PER_HOUR` | no | Per-client limits; in Postgres mode the buckets are shared across instances |
| `LISTING_TTL_DAYS`, `ORDER_PAYMENT_TTL_MIN`, `ORPHAN_UPLOAD_HOURS` | no | Listing expiry (30d), order hold window (24h), orphan upload sweep (24h) |

After the first deploy, redeploy from the repo:

```bash
cd backend
vercel deploy --prod --yes
```

The production alias looks like:

```
https://backend-delta-green-77.vercel.app
```

The deployment URL (`backend-<hash>-...vercel.app`) is protected by Vercel
Authentication. Use the alias for public API calls. Check it:

```bash
curl https://backend-delta-green-77.vercel.app/api/health
# {"status":"ok","store":"postgres","ai":"vlm:gemini-3.5-flash-lite","listings":N,"requests":M}
```

`ai` is `vlm:<model>` when a hosted key is configured, or `none` otherwise. Vercel
can scale to zero and start a fresh container for the next request; the first
photo on a new instance waits on the hosted model (seconds, capped by
`VLM_TIMEOUT_S`, default 30s). The model answer is cached in memory for repeated
identical photos in `app/ai/cache.py`.

Vercel Hobby caps the request body at 4.5MB. The frontend already shrinks photos
to a 1600px JPEG before upload, and the backend also refuses an over-cap `/api`
body with a 413 before parsing (`app/core/bodycap.py`). A very large or unusual
file can still be refused; resize it or raise the limit on a paid plan.

## 3. Frontend on Vercel

This is React + Vite, not Next.js. The variable is `VITE_API_BASE`, not
`NEXT_PUBLIC_API_URL`. The analyze call is `POST /api/analyze` with a multipart
`file`.

The frontend is the only public URL. `frontend/vercel.json` rewrites `/api/*` and
`/uploads/*` to the backend alias, so the browser calls the same origin and CORS
never enters the picture:

```json
"rewrites": [
  {
    "source": "/api/(.*)",
    "destination": "https://backend-delta-green-77.vercel.app/api/$1"
  },
  {
    "source": "/uploads/(.*)",
    "destination": "https://backend-delta-green-77.vercel.app/uploads/$1"
  }
]
```

`frontend/index.html` loads Cesium 1.119.0 from jsDelivr with SHA-384 SRI hashes
and `crossorigin="anonymous"`; Google Fonts are still external. The response
headers in `frontend/vercel.json` include a **report-only** CSP (watch the
console before promoting it to enforcing), `X-Content-Type-Options`,
`Referrer-Policy`, `Permissions-Policy`, `X-Frame-Options` and COOP.

Build without `VITE_API_BASE`. It defaults to an empty string, which makes every
fetch relative:

```bash
cd frontend
vercel deploy --prod --yes --project fullstackproject
```

The Vercel project is `fullstackproject`. Its production deployment gets an
auto-generated URL, and the public URL is the alias:

```
https://fullstackproject-app.vercel.app
```

`fullstackproject.vercel.app` was already taken, so the public alias has the `-app`
suffix. After every production deploy, point the alias at the new deployment:

```bash
vercel alias set <deployment-url> fullstackproject-app.vercel.app
```

The alias does not follow new deployments by itself. Use the deployment URL
printed by `vercel deploy` (or `--json` and read `.deployment.url`). Skipping this
step leaves the old build live at the public URL.

The project has Vercel Authentication turned off (`ssoProtection: null`). Check
it with:

```bash
vercel project protection fullstackproject
```

If the backend alias changes, update the rewrite and redeploy. The frontend URL
stays the same.

### GitHub vs local deploy

If the Vercel project is connected to GitHub, Vercel builds from the repository's
`main` branch — commits must be pushed to GitHub first. If you deploy with the
`vercel deploy` commands above, Vercel uploads the local folder directly and a
push is not required. Local commits do not reach GitHub until `git push origin main`.

## 4. Check the live app

```bash
curl https://fullstackproject-app.vercel.app/api/health
# {"status":"ok","store":"postgres","ai":"vlm:gemini-3.5-flash-lite","listings":N,"requests":M}
```

Open that same frontend URL and upload a photo. A real demolition photo should
return detections and a listing draft. A bedsheet, person or food photo should
come back with `is_construction_site: false` and no listings. `?debug=1` on the
analyze URL returns the internal detection state locally; the Cloudflare edge
rule blocks that query in production once the domain is proxied.

The live frontend has four tabs: Upload + AI, Marketplace, Smart Match, Requests.
Account profile, password reset and reports live in the topbar/marketplace
modals. The payments tab was dropped for now; the order/UPI endpoints remain
available in the API.

## 5. Photos

`UPLOAD_DIR` defaults to `backend/uploads`. The Dockerfile sets it to
`/tmp/uploads` because Vercel, Spaces, Render and Fly disks are ephemeral.

Photos are also written into Postgres: `save_image` stores the bytes in
`urbanmine_images`, and `GET /uploads/{fid}` serves the disk copy when it is warm
and the database copy when it is not. A listing's photo therefore survives a
restart, and only `DELETE /api/listings/{id}` removes it when no other listing
points at the same file. Uploads that never became a listing are swept in the
background after `ORPHAN_UPLOAD_HOURS` (default 24h) by `app/storage/cleanup.py`.

If photo volume grows past a few GB, move to S3, Cloudflare R2 or Neon Object
Storage and store the public URL. That is a `store.py` change.

## 6. Backups and logs

See [`OPERATIONS.md`](OPERATIONS.md) for backup/restore (`scripts/backup.py`),
access logs (`LOG_LEVEL=INFO`, `X-Request-ID`), CI checks and the env checklist.
Run one Postgres backup + restore drill before relying on it for real data.

## 7. Other hosts

Hugging Face Docker Spaces now require PRO ($9/month). `scripts/deploy-space.sh`
still uploads a clean copy and writes the Space card into the staged build.

Options that do not charge monthly:

- Oracle Cloud Always Free: an ARM VM with enough RAM to run the slim Dockerfile;
  you manage the VM, TLS and restarts.
- Modal: monthly free credits; runs the same container serverless.
- A local machine plus a Cloudflare tunnel: free, but the laptop must stay awake.
- Render: `render.yaml` is included (`standard` plan, health check `/api/health`,
  `UPLOAD_DIR=/tmp/uploads`, `TRUST_PROXY_HEADERS=1`). The slim image now fits a
  smaller instance than the old YOLO image did, so lower the plan if you prefer.

## 8. Local JSON mode

With no `DATABASE_URL`, the app uses `backend/data.json` and `backend/uploads/`,
same as before. The row-locked transactions and shared rate limits only apply in
Postgres mode; JSON mode uses an in-process lock and in-memory buckets. Nothing
else changes. The test suite uses this mode.

## 9. Run the container locally

```bash
docker build -t urbanmine-api backend
docker run --rm -p 8000:8000 -e PORT=8000 urbanmine-api
```

The image listens on `PORT` and falls back to 7860, so the same build works on
Vercel, Render and a Space. There are no weights to load in the slim image; the
first analyze still waits on the hosted model.

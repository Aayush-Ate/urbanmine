# UrbanMine

A demolition site is a mine. Everything in a building that comes down was already
paid for once, and most of it goes straight to a landfill. UrbanMine photographs
the site, names what is still worth money with a quantity and a salvage price,
and turns it into a listing a buyer can search and match against.

The loop is:

```
photo → Upload tab → POST /api/analyze → contractor edits → POST /api/listings
buyer → Marketplace / Smart Match → POST /api/requests → contractor accepts
```

## Stack

- **Frontend**: React 18 + Vite 5, Cesium 3D globes, GSAP minimal motions
- **Backend**: FastAPI container on Vercel (slim image, ~655 MB), Neon Postgres (or `data.json` fallback)
- **Vision**: One hosted Gemini model (`gemini-3.5-flash-lite` by default, `VLM_MODEL` can switch to `gemini-4-hydrogen` if desired). The four local passes (YOLOv8n, YOLOE/World, colour, CLIP) are gone — no torch, ultralytics, transformers, or CLIP dependency is required for the default path. A `requirements-slim.txt` keeps only the runtime deps.
- **Auth**: JWT sessions via `/api/auth/register`, `/api/auth/login`, `/api/auth/me`, with profile editing, password reset, email verification, logout-all and a public seller profile
- **Orders/UPI**: accepting a request creates an order with a server-calculated paise total and a standard `upi://pay` intent; the buyer submits a UTR, the seller approves or rejects it, and unpaid orders expire back to stock
- **Measure**: 4‑corner perspective ruler (restored from pre‑zip tarball) + 2‑tap ruler; math in `src/lib/measureMath.js`
- **Illustrations**: Four unDraw‑style SVG cards (sign‑in, upload, no‑matches, analysis error), recoloured to the app amber accent (`#fbb833`)

It runs with zero keys. A key upgrades detection to a single hosted call instead of the
four local passes; without a key the `/api/analyze` route returns 503 `model:unavailable`.

## Run it

Two terminals. Backend first, because the frontend proxies `/api` and `/uploads` to it.

```bash
cd backend
pip install -r requirements-slim.txt          # torch/ultralytics/transformers NOT needed for default path
python -m uvicorn app.main:app --port 8000    # http://localhost:8000/docs
```

```bash
cd frontend
npm install
npm run dev                                   # http://localhost:5173
```

Check both in one line:

```bash
curl -s http://localhost:8000/api/health
```

`/api/health` also tells you where the data is going: `"store": "postgres"` or
`"store": "json"`. Load `backend/.env` first if you want Postgres locally:

```bash
cd backend
set -a; . ./.env; set +a
python -m uvicorn app.main:app --port 8000
```

### Tests

```bash
cd backend
python -m pytest -q                           # 219 tests, all stdlib‑only; VLM stubbed
```

### Docker

If you have Docker and do not want to install the Python dependencies locally:

```bash
docker build -t urbanmine-api backend
docker run --rm -p 8000:8000 urbanmine-api
```

The slim image does not install torch/ultralytics/transformers; a heavy `Dockerfile.full`
is kept for occasional local weight‑load testing. Cold starts are fast because the
model is hosted.

## The tree

```text
urbanmine/
├── README.md              this file: run it, find it
├── AGENTS.md              rules for whoever (or whatever) edits this next
├── LICENSE                MIT
├── render.yaml            Render blueprint, docker runtime
├── docker-compose.yml     optional local Postgres for testing the pg path
├── docs/
│   ├── SYSTEM-DESIGN.md       what the system is: boxes, flows, data, failure modes
│   ├── AI.md                  which model, why, and how to switch providers
│   ├── SECURITY.md            the audit: findings, fixes, residual risk
│   ├── DECISIONS.md           why docker, why Neon, why Postgres and not SQLite,
│   │                          and where each hard problem was actually solved
│   ├── DEPLOY.md              live URLs and every deploy command
│   ├── OPERATIONS.md          backups, restore, logs, health checks
│   └── PROJECT-FULLSTACK.md   module-by-module code reference
├── scripts/
│   ├── backup.py          zip state + photos; restore from archive
│   ├── publish-here.py    publish frontend/dist to here.now
│   ├── publish-pick.py    publish a few times, keep the nicest slug
│   └── deploy-space.sh    clean copy of backend/ to a Hugging Face Space
├── backend/
│   ├── app/
│   │   ├── main.py            routes only
│   │   ├── schemas.py         what JSON is valid
│   │   ├── core/
│   │   │   ├── catalog.py     16 materials: units, salvage prices, CO2, prompts, gates
│   │   │   ├── scoring.py     distance + match score + quantity
│   │   │   ├── ratelimit.py   per-client limit; memory or shared store bucket
│   │   │   ├── reqlog.py      access log line + X-Request-ID
│   │   │   ├── bodycap.py     refuse over-cap request bodies before parsing
│   │   │   ├── listings.py    expiry, duplicate guard, stock reserve/release
│   │   │   ├── orders.py      order state machine, paise totals, UPI intent
│   │   │   ├── search.py      free-text search with catalog synonyms
│   │   │   ├── mailer.py      SMTP delivery when configured, log otherwise
│   │   │   └── notifications.py plain-text email wording
│   │   ├── ai/
│   │   │   ├── cache.py       bounded in-memory cache of photo analyses
│   │   │   ├── vision.py      Gemini‑only: detect_materials / provider_name / AnalysisUnavailable / _last_debug
│   │   │   └── vlm.py         hosted model: vlm_detect / model_id / DEFAULT_CONFIG / last_error
│   │   └── storage/
│   │       ├── store.py       Postgres or data.json, plus the photo bytes
│   │       ├── cleanup.py     delete uploads no listing references
│   │       └── images.py      resize to 1600px, thumbnail to 480px
│   ├── requirements.txt     still lists torch/ultralytics/transformers for the
│   │                            legacy path; VLM‑only runs on requirements‑slim.txt
│   ├── requirements-slim.txt  torch‑free runtime deps (fastapi, uvicorn, etc.)
│   ├── Dockerfile           slim (no weights), ~84 MB container
│   ├── Dockerfile.full      heavy (weights included), for occasional local testing
│   ├── .env.example
│   └── vercel.json          framework: container
└── frontend/
    ├── index.html
    ├── vite.config.js         port 5173, proxy to 8000, HTTPS for phone camera
    ├── vercel.json            /api and /uploads rewrites to the backend alias
    ├── package.json
    └── src/
        ├── main.jsx
        ├── App.jsx            shell + Upload / Market / Match / Requests
        ├── components/
        │   ├── LocationPicker.jsx
        │   ├── MeasureModal.jsx   4‑corner + 2‑tap ruler
        │   ├── AuthModal.jsx    sign‑in / sign‑up / forgot + reset password
        │   ├── ProfileModal.jsx account edit, verify email, password, delete
        │   ├── ReportModal.jsx  report a listing
        │   └── ScanIllustration.jsx amber loader
        ├── lib/
        │   ├── cesium.js
        │   └── measureMath.js
        ├── styles/styles.css
        └── assets/
            ├── signin.svg     unDraw‑style, amber recoloured
            ├── upload.svg     unDraw‑style, amber recoloured
            ├── search.svg     unDraw‑style, amber recoloured
            └── offline.svg    unDraw‑style, amber recoloured
```

Not in git: `node_modules`, `frontend/dist`, `*.pt` (auto‑downloaded), `uploads/`,
logs, `.env`. `data.json` is tracked on purpose — it is the fallback store, and it
stays empty until someone publishes while running in json mode.

## One file, one question

The backend used to be one big `main.py`. It is now seven small modules, and the
rule is that each one answers exactly one question. If you cannot answer "what
question does this file answer" in one sentence, the file is doing too much.

| File | Answers |
|---|---|
| `app/main.py` | What does the HTTP surface look like? Routes only: parse, call one function, return. No AI, no maths. |
| `app/schemas.py` | What JSON is legal? Pydantic shapes, no logic. |
| `app/core/catalog.py` | What is a material, what is it worth? 16 materials, units, salvage prices, CO2 factors, ~60 detection prompts, the hard negatives. |
| `app/core/scoring.py` | How near, how much, how good a match? `haversine_km`, `qty_for`, `match_score`. Pure maths, no I/O. |
| `app/ai/vision.py` | What is in this photo? Gemini‑only: returns `AnalysisUnavailable` → 503 instead of an empty "clean site". |
| `app/ai/vlm.py` | What is in this photo, answered by a hosted model in one call? Validated against the catalog; returns `None` so the local path can take over. |
| `app/core/ratelimit.py` | How often may one client call the expensive route? Memory bucket in JSON mode, shared store bucket in Postgres mode. |
| `app/core/reqlog.py` | What happened on this request? Access log line and `X-Request-ID`, no bodies or tokens. |
| `app/core/bodycap.py` | How big may a request body be? Refuses over-cap `/api` bodies before multipart/JSON parsing. |
| `app/core/listings.py` | Listing lifecycle: expiry, duplicate guard, stock reserve/release. Pure, `now` passed in. |
| `app/core/orders.py` | What happens to money and stock? Order state machine, paise totals and standard UPI deep-link format. Pure, no I/O. |
| `app/core/search.py` | Free-text search expanded with the catalog's buyer synonyms. Pure, no I/O. |
| `app/ai/cache.py` | Has this photo already been analysed? Bounded in-memory LRU keyed by model + image hash. |
| `app/core/mailer.py` | How does email leave the server? SMTP when configured, a log line otherwise; never raises. |
| `app/core/notifications.py` | What do the emails say? Plain-text account and request messages, no I/O. |
| `app/storage/cleanup.py` | Which uploads has no listing used in a while? Finds and removes orphan photos. |
| `app/storage/store.py` | Where do listings live? Postgres when `DATABASE_URL` is set, `data.json` when it is not. Same two functions either way. |
| `app/storage/images.py` | How big is a stored photo? One bounded 1600px copy and one 480px thumbnail. |

Frontend is the same idea: `App.jsx` for the shell and the four panels,
`LocationPicker` for "where is this", `MeasureModal` + `measureMath` for "how
big is this", `cesium.js` for the globe, `styles.css` for the look.
`AuthModal.jsx` covers sign-in, sign-up, forgot password and token reset;
`ProfileModal.jsx` edits profile, verifies email, changes password, signs out
other sessions and deletes the account; `ReportModal.jsx` reports a listing.
`ScanIllustration.jsx` is the amber loader. The Payments tab was dropped for now;
order/UPI endpoints remain API-only in the backend.
Match score is material 40, quantity 25, distance 20 (zero past 50 km), condition 15.
Quantities come from measured coverage, never from a random number.

## Data: Postgres if you set it, JSON if you don't

`store.py` checks `DATABASE_URL`. Set it and the state is one JSONB row in Neon,
and photos are `BYTEA` rows next to it. Leave it empty and everything lives in
`backend/data.json` plus `backend/uploads/`.

Nothing else in the app changes, because nothing else calls the database
directly. `/api/health` tells you which mode is live.

## Why the stack looks like this

Short version, because these questions get asked every time someone new opens
the repo:

- **Docker** — the backend is a container because the slim image is ~655 MB and the
  heavy image with weights is ~2.43 GB. The container ships on Vercel's runtime.
- **Neon** — serverless Postgres with a pooled connection string, because the
  container opens a short connection per request and instances come and go.
- **Postgres, not SQLite** — SQLite is a file on one disk. The backend runs on
  hosts that throw the disk away between requests and run more than one
  instance, so a file is not a database here. Postgres is one address everyone
  can see.
- **FastAPI, not Express** — the AI is Python. Calling python from Node per
  photo would add a hop and a failure mode for nothing.
- **Cesium, not Leaflet** — satellite-first presentation with a terrain and 3D
  tiles path, and one helper that covers both globes.
- **Gemini Flash‑Lite default** — the hosted model answers all four questions
  (material, quantity, condition, construction‑site?) in a single request, so
  the four local passes (YOLOv8n, YOLOE/World, colour, CLIP) and their
  600 MB of weights are no longer needed by default.
- **Vercel deployment** — frontend + backend container + Neon; aliases
  `fullstackproject-pearl` and `fullstackproject-app` follow new deploys.

Full reasoning, including what each choice cost us, is in
[`docs/DECISIONS.md`](docs/DECISIONS.md). The "where did we actually fix that"
table is at the bottom of the same file.

## Deploying

Frontend on Vercel, backend on Vercel container runtime, database on Neon. The
frontend is the only public URL; its `vercel.json` rewrites `/api` and
`/uploads` to the backend alias, so the browser never makes a cross-origin call.

Every command, the aliases, the env variables and the traps (the alias does not
follow new deployments, Hobby caps the body at 4.5MB, Vercel needs
`TRUST_PROXY_HEADERS=1`) are in [`docs/DEPLOY.md`](docs/DEPLOY.md). Backups,
logs and CI are in [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

### Production state (as of this repo)

- **Backend**: `backend-delta-green-77` — slim container, hosted vision model
  (`vlm:gemini-3.5-flash-lite` by default), Postgres store with row-locked writes.
  `GET /api/health` returns `status`, `store`, `ai`, `listings` and `requests`.
- **Frontend**: `fullstackproject-app` (alias for the current frontend project);
  four tabs — Upload + AI, Marketplace, Smart Match, Requests — plus account
  profile, password reset and listing report modals. Cesium loads with SRI hashes;
  CSP is report-only.
- **Deploy notes**: local commits only reach a GitHub-connected Vercel build after
  `git push origin main`; `vercel deploy` uploads the local folder directly.
  Run the checks in `docs/DEPLOY.md` §4 after every deploy.

## Sharing while the backend is local

Any share link is a frozen frontend build wired through a tunnel to a laptop. It
dies when the laptop sleeps or the tunnel restarts, and an anonymous slug cannot
be revived. So: demo on localhost, publish only when explicitly asked.

- Same Wi‑Fi phone: `HTTPS=1 npm run dev -- --host`, open
  `https://<mac-lan-ip>:5173`, accept the self‑signed cert. HTTPS is what
  unlocks camera and geolocation on mobile browsers.
- Public link: `cloudflared tunnel --url http://localhost:8000`, then
  `VITE_API_BASE=<url> npm run build` in `frontend/`, then
  `python scripts/publish-here.py`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `connection refused :8000` | Backend is not running. Check terminal 1, and that the interpreter has the requirements. |
| `Analysis failed` | Backend down, or the file is over 25MB. Read the backend log. |
| First photo is slow | Normal on a cold container: the hosted model round trip (~1-3s), or a timeout if the key/quota is missing. |
| `No GPS tag` | Screenshots and downloads have no EXIF. Use search, a preset, device GPS, or tap the map. |
| Globe is dark | The Cesium CDN did not load. The pickers still work. |
| Port busy | `lsof -ti:5173 \| xargs kill`, same for 8000. |
| Old UI | `⌘⇧R`. Dev hot‑reloads; `dist/` only matters for `npm run preview`. |
| Photos 404 after a while | The host wiped its disk. `save_image` keeps a copy in Postgres; in json mode the file is gone. |
| Auth 401 on login | Missing `name` in register payload → 422; bad credentials → 401; no token → 401 on `/api/auth/me`. |

## Where to read next

- [`docs/SYSTEM-DESIGN.md`](docs/SYSTEM-DESIGN.md) — the whole system on one page:
  boxes, flows, data shape, failure modes, and why the deploy is the size it is.
- [`docs/AI.md`](docs/AI.md) — which model, why, and how to switch providers.
- [`docs/SECURITY.md`](docs/SECURITY.md) — what was audited, what was fixed, what
  is still open before a real launch.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — why each piece is what it is, what
  it cost, and where the hard bugs were solved.
- [`docs/PROJECT-FULLSTACK.md`](docs/PROJECT-FULLSTACK.md) — the codebase
  module by module.
- [`docs/DEPLOY.md`](docs/DEPLOY.md) — hosts, aliases, deploy commands.
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — backups, restore, access logs, CI checks.
- [`AGENTS.md`](AGENTS.md) — the rules for editing this repo.
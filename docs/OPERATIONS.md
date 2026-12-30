# Operations: backups, logs, checks

The runbook for keeping UrbanMine healthy after it is deployed. Nothing here
needs a new service. Host URLs and deploy commands stay in
[`DEPLOY.md`](DEPLOY.md).

## Health

`GET /api/health` is the liveness probe. It returns the store mode (`postgres` or
`json`), the configured vision provider, and listing/request counts. A non-200
or a timeout means the backend or its database is down; point the host's health
check at this route (`render.yaml` already does).

## Logs

Set `LOG_LEVEL=INFO` on the service to emit one access-log line per request:

```
2026-12-30 12:00:00,000 INFO urbanmine.requests GET /api/orders 200 41ms rid=8f3c2a1b9d0e
```

Every response also carries `X-Request-ID` (`rid` above), so a user's report can
be matched to the exact line. Bodies, query strings and Authorization headers
are not logged, so tokens and passwords never appear in logs. Model failures log
a warning under `app.ai.vlm`. Logs stay on stdout/stderr; shipping them to an
external monitor is still open.

## Backups

The state is small enough to zip: one JSON document plus generated photos.

```bash
# JSON store (default): reads backend/data.json and backend/uploads
python scripts/backup.py --out backups --keep 14

# Postgres store: reads DATABASE_URL (needs psycopg, already in requirements-slim)
DATABASE_URL=... python scripts/backup.py --out backups --keep 14
```

Each run writes `backups/urbanmine-backup-YYYYMMDD-HHMMSS.zip` containing
`state.json` and `uploads/<fid>.jpg`, then prunes all but the newest `--keep`
archives. `--no-images` skips photos (state only). The archive is written via a
temp file and renamed, so a partial backup never looks complete.

Schedule it on the host (cron example, every night at 02:15):

```cron
15 2 * * * cd /srv/urbanmine && python scripts/backup.py --out /srv/backups --keep 14 >> /var/log/urbanmine-backup.log 2>&1
```

Keep copies off the same disk (object storage or another host).

### Restore

Stop the backend first, then:

```bash
# JSON store: writes backend/data.json and backend/uploads
python scripts/backup.py --restore backups/urbanmine-backup-YYYYMMDD-HHMMSS.zip --yes

# Postgres store: upserts the state row and photo rows from the archive
DATABASE_URL=... python scripts/backup.py --restore backups/urbanmine-backup-YYYYMMDD-HHMMSS.zip --yes
```

Only generated photo names (`[A-Za-z0-9]{1,40}.jpg`) are restored, so a crafted
archive cannot write outside the uploads folder. After restoring, start the
backend and check `/api/health` and a known listing. The Postgres branch of
`backup.py` has not been run against a live database in this repo; do one
download-and-restore drill before relying on it for a real launch.

## Writes and rate limits on Postgres

With `DATABASE_URL` set:

- `with db_lock:` is a row-locked transaction (`SELECT ... FOR UPDATE` on the
  state row). That serialises read-modify-write route blocks across instances
  instead of letting two workers overwrite each other.
- Rate-limit buckets (`DbWindow`) are stored in the same state row, so every
  instance shares the analyse/login/register/email/report limits.
- In JSON mode both stay in-process (one RLock, in-memory buckets), which is
  fine for local dev and single-process demos.

Photos are still served by the API (`urbanmine_images` in Postgres, the uploads
folder in JSON mode). Moving them to object storage with signed URLs is a later
step.

## Automated checks

`.github/workflows/ci.yml` runs on every push and pull request:

- backend: `pip install -r requirements-slim.txt`, `pip-audit`, then
  `python -m unittest discover -s tests -v` (models stubbed; no weights needed)
- frontend: `npm ci`, `npm audit --omit=dev --audit-level=high`, `npm run build`

Locally the same checks are:

```bash
cd backend && python -m unittest discover -s tests -v
cd frontend && npm run build
```

## Environment checklist

| Variable | Why |
|---|---|
| `JWT_SECRET` | Long random string; without it logins die on restart |
| `TRUST_PROXY_HEADERS=1` | Only behind a proxy that overwrites the address headers |
| `ALLOWED_ORIGINS` | Pin to the frontend origin when the backend is public |
| `DATABASE_URL` | Postgres store, row-locked writes, shared rate limits |
| `LOG_LEVEL=INFO` | Request log lines with request ids |
| `ADMIN_EMAILS` | Moderation access; empty means no admin |
| `SMTP_*` | Email delivery; without it mail is logged and skipped |
| `ORDER_PAYMENT_TTL_MIN` | How long an accepted order holds reserved stock |
| `VLM_API_KEY` / `GEMINI_API_KEY` | Hosted photo analysis |

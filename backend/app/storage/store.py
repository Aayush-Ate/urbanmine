"""Listings and requests live in Postgres when DATABASE_URL is set.

Without DATABASE_URL they live in data.json, so local dev needs no database.
The rest of the app only calls load_db() and save_db(), so it does not care
which one is active.

The Postgres shape is one JSONB row. That keeps the MVP simple and means the
same dict goes in and comes out. Writes take a row lock for the whole
`with db_lock:` block (see `_PgRowLock`), so two instances can no longer load
the same snapshot and overwrite each other under light traffic. Heavy write
traffic still wants proper tables and row-level updates.
"""
import contextvars
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

# this file moved to app/storage/, so the backend folder is two levels up.
# data.json and uploads/ stay next to requirements.txt, not inside the package.
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_FILE = Path(os.getenv("DATA_FILE") or (BASE_DIR / "data.json"))
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR") or (BASE_DIR / "uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

# Routes do load_db() -> mutate -> save_db() as separate calls, and FastAPI
# runs sync routes in parallel worker threads. In JSON mode one RLock serialises
# them inside this process. In Postgres mode db_lock is a row-locked transaction
# (see _PgRowLock) so two instances serialise on the state row instead.
db_lock = threading.RLock()

# The transaction currently open on this thread/context, when db_lock is
# _PgRowLock, plus a per-context stack so nested blocks do not reuse state.
_active_tx = contextvars.ContextVar("urbanmine_db_tx", default=None)
_tx_stack = contextvars.ContextVar("urbanmine_db_tx_stack", default=None)

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS urbanmine_state (
    id INTEGER PRIMARY KEY,
    data JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""

CREATE_IMAGES = """
CREATE TABLE IF NOT EXISTS urbanmine_images (
    id TEXT PRIMARY KEY,
    bytes BYTEA NOT NULL,
    content_type TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


def _pg_connect(autocommit=True):
    # one short connection per call. Neon likes this and there is no pool to leak.
    try:
        import psycopg
    except ImportError:
        raise RuntimeError(
            "DATABASE_URL is set but psycopg is missing. "
            "Run: pip install 'psycopg[binary]'"
        )
    return psycopg.connect(DATABASE_URL, autocommit=autocommit)


class _PgRowLock:
    """`with db_lock:` as one row-locked transaction against the state row.

    SELECT ... FOR UPDATE serialises writers across every backend instance, so
    a route's load -> mutate -> save cannot lose another instance's change.
    State lives in a per-context stack, so two worker threads never share a
    connection and nested use reuses the open transaction instead of
    deadlocking on the same row with a second connection.
    """

    def __enter__(self):
        stack = _tx_stack.get()
        if stack is None:
            stack = []
            _tx_stack.set(stack)
        if stack:
            frame = stack[-1]
            frame["tx"]["depth"] += 1
            stack.append({"nested": True, "tx": frame["tx"]})
            return self
        conn = _pg_connect(autocommit=False)
        try:
            conn.execute(CREATE_TABLE)
            # Create the row if missing before locking it; ON CONFLICT leaves
            # an existing state untouched.
            conn.execute(
                "INSERT INTO urbanmine_state (id, data) VALUES (1, '{}'::jsonb) "
                "ON CONFLICT (id) DO NOTHING"
            )
            row = conn.execute(
                "SELECT data FROM urbanmine_state WHERE id = 1 FOR UPDATE"
            ).fetchone()
            raw = row[0] if row else {}
            if not isinstance(raw, dict):
                raw = json.loads(raw)
            tx = {"conn": conn, "db": _normalize_db(raw), "saved": False, "depth": 1}
            token = _active_tx.set(tx)
            stack.append({"nested": False, "tx": tx, "conn": conn, "token": token})
            return self
        except BaseException:
            conn.close()
            raise

    def __exit__(self, exc_type, exc, tb):
        stack = _tx_stack.get()
        if not stack:
            return False
        frame = stack.pop()
        tx = frame["tx"]
        if frame["nested"]:
            tx["depth"] -= 1
            return False
        try:
            if exc_type is None:
                frame["conn"].commit()
            else:
                frame["conn"].rollback()
        finally:
            try:
                _active_tx.reset(frame["token"])
            except (ValueError, LookupError):
                pass
            frame["conn"].close()
        return False


if DATABASE_URL:
    db_lock = _PgRowLock()


def _normalize_db(db):
    if not isinstance(db, dict):
        db = {}
    db.setdefault("listings", [])
    db.setdefault("requests", [])
    db.setdefault("users", [])
    return db


def load_db():
    tx = _active_tx.get()
    if tx is not None:
        # Inside a Postgres db_lock block, use the row-locked snapshot.
        return tx["db"]
    if DATABASE_URL:
        with _pg_connect() as conn:
            conn.execute(CREATE_TABLE)
            row = conn.execute("SELECT data FROM urbanmine_state WHERE id = 1").fetchone()
        if row:
            raw = row[0] if isinstance(row[0], dict) else json.loads(row[0])
            return _normalize_db(raw)
        return _normalize_db({})

    if DATA_FILE.exists():
        try:
            return _normalize_db(json.loads(DATA_FILE.read_text()))
        except Exception:
            pass
    return _normalize_db({})


def save_db(db):
    tx = _active_tx.get()
    if tx is not None:
        from psycopg.types.json import Jsonb
        tx["conn"].execute(
            "INSERT INTO urbanmine_state (id, data) VALUES (1, %s) "
            "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()",
            (Jsonb(db),),
        )
        tx["db"] = db
        tx["saved"] = True
        return
    if DATABASE_URL:
        from psycopg.types.json import Jsonb
        with _pg_connect() as conn:
            conn.execute(CREATE_TABLE)
            conn.execute(
                "INSERT INTO urbanmine_state (id, data) VALUES (1, %s) "
                "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()",
                (Jsonb(db),),
            )
        return

    # WHY write-then-rename: writing data.json in place left a truncated file if
    # the process died mid-write, and load_db() read that as an empty database,
    # so the next save silently erased every listing and account.
    tmp = DATA_FILE.with_name(f"{DATA_FILE.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(db, indent=2))
    os.replace(tmp, DATA_FILE)


def save_image(fid, raw, content_type="image/jpeg"):
    # keep the photo in postgres too. vercel throws away the function disk
    # between requests, so the file we wrote is gone by the time a buyer
    # opens the listing. the db row is what actually survives.
    if not DATABASE_URL:
        return
    with _pg_connect() as conn:
        conn.execute(CREATE_IMAGES)
        conn.execute(
            "INSERT INTO urbanmine_images (id, bytes, content_type) VALUES (%s, %s, %s) "
            "ON CONFLICT (id) DO NOTHING",
            (fid, raw, content_type),
        )


def delete_image(fid):
    # fid arrives from a URL, so it is re-checked here: a name with a separator
    # or a leading dot would otherwise resolve outside UPLOAD_DIR.
    if not fid or "/" in fid or "\\" in fid or fid.startswith("."):
        return
    # drop the disk copy (a cache) and the postgres row (the real one)
    try:
        (UPLOAD_DIR / fid).unlink(missing_ok=True)
    except OSError:
        pass
    if not DATABASE_URL:
        return
    with _pg_connect() as conn:
        conn.execute(CREATE_IMAGES)
        conn.execute("DELETE FROM urbanmine_images WHERE id = %s", (fid,))


def load_image(fid):
    # returns (bytes, content_type) or (None, None) if we never saved it
    if not DATABASE_URL:
        return None, None
    with _pg_connect() as conn:
        conn.execute(CREATE_IMAGES)
        row = conn.execute(
            "SELECT bytes, content_type FROM urbanmine_images WHERE id = %s", (fid,)
        ).fetchone()
    if not row:
        return None, None
    return bytes(row[0]), row[1]


# The only names the server generates for uploads (photo and thumbnail).
_GENERATED_JPG = re.compile(r"[A-Za-z0-9]{1,40}\.jpg")


def prune_images(keep_ids, max_age_s, now=None):
    """Delete generated images no listing references and older than max_age_s.

    Covers the disk copies (the JSON store and the warm cache) and the Postgres
    rows. Files whose names the server did not generate are left alone, and a
    negative age disables the sweep. Returns the number removed.
    """
    max_age_s = float(max_age_s)
    if max_age_s < 0:
        return 0
    cutoff = (time.time() if now is None else float(now)) - max_age_s
    keep = set(keep_ids or ())
    removed = 0
    if UPLOAD_DIR.exists():
        for path in UPLOAD_DIR.iterdir():
            if not _GENERATED_JPG.fullmatch(path.name) or path.name in keep:
                continue
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
    if DATABASE_URL:
        with _pg_connect() as conn:
            conn.execute(CREATE_IMAGES)
            if keep:
                cur = conn.execute(
                    "DELETE FROM urbanmine_images WHERE created_at < to_timestamp(%s) "
                    "AND NOT (id = ANY(%s::text[]))",
                    (cutoff, sorted(keep)),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM urbanmine_images WHERE created_at < to_timestamp(%s)",
                    (cutoff,),
                )
            removed += cur.rowcount or 0
    return removed

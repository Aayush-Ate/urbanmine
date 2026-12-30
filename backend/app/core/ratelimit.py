"""A per-client limit for the expensive route and the auth routes.

Two backends answer the same `allow(key)` question:
- `SlidingWindow` is in memory and per instance (JSON store / local dev). A
  restart forgets the counts and two instances count separately.
- `DbWindow` keeps the buckets in the shared store row and is chosen
  automatically when DATABASE_URL is set, so every Postgres-backed instance
  shares the same limit. That row is the same one writes lock, so the bucket
  is consistent across instances without Redis.
"""
import os
import threading
import time


def _proxy_headers_trusted() -> bool:
    """Whether a proxy we control in front of us sets the address headers.

    WHY this is off by default: the headers are client input. A direct caller
    can send a new CF-Connecting-IP or X-Forwarded-For on every request and
    get a fresh rate-limit bucket each time, which is the same as no limit.
    Turn it on (TRUST_PROXY_HEADERS=1) only where Vercel, Cloudflare or a
    tunnel overwrites the header, and never on a directly reachable port.
    """
    return (os.getenv("TRUST_PROXY_HEADERS") or "").strip().lower() in {"1", "true", "yes"}


def client_ip(request) -> str:
    """The caller's IP, looked through the proxy in front of us.

    Vercel (and Cloudflare, once it is in front) terminate TLS, so
    request.client.host is the *proxy*, not the user. Keying the limiter on it
    gives every visitor one shared bucket — 20 analyses a minute for the whole
    site instead of 20 per person. These headers carry the real address.

    CF-Connecting-IP first: Cloudflare sets it at the edge and does not let a
    client forge it. X-Forwarded-For next, for the Vercel rewrite path. The
    socket peer is the last resort and the only one that works locally.

    Both are only read when TRUST_PROXY_HEADERS is on: without a proxy that
    overwrites them, they are just whatever the caller typed.
    """
    headers = getattr(request, "headers", None) or {}
    if _proxy_headers_trusted():
        for name in ("cf-connecting-ip", "x-real-ip"):
            value = (headers.get(name) or "").strip()
            if value:
                return value
        forwarded = (headers.get("x-forwarded-for") or "").strip()
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
    client = getattr(request, "client", None)
    return getattr(client, "host", None) or "unknown"


class SlidingWindow:
    """Allow `limit` calls per key inside `window_s` seconds."""

    def __init__(self, limit, window_s):
        self.limit = max(1, int(limit))
        self.window_s = float(window_s)
        self._hits = {}
        self._lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window_s]
            allowed = len(hits) < self.limit
            if allowed:
                hits.append(now)
            self._hits[key] = hits
            # keys that went quiet are dropped, so the dict cannot grow forever
            if len(self._hits) > 2048:
                self._hits = {
                    k: v for k, v in self._hits.items()
                    if v and now - v[-1] < self.window_s
                }
            return allowed


class DbWindow:
    """Sliding window persisted in the shared store row (Postgres mode)."""

    def __init__(self, limit, window_s):
        self.limit = max(1, int(limit))
        self.window_s = float(window_s)

    def allow(self, key):
        from app.storage import store
        now = time.time()
        with store.db_lock:
            db = store.load_db()
            buckets = db.setdefault("rate_limits", {})
            old = buckets.get(key, [])
            hits = [t for t in old if now - t < self.window_s]
            allowed = len(hits) < self.limit
            if allowed:
                hits.append(now)
            changed = allowed or len(hits) != len(old)
            buckets[key] = hits
            if len(buckets) > 2048:
                buckets = {
                    k: v for k, v in buckets.items()
                    if v and now - v[-1] < self.window_s
                }
                db["rate_limits"] = buckets
                changed = True
            if changed:
                store.save_db(db)
            return allowed


def make_window(limit, window_s):
    """Shared store bucket when Postgres is configured, memory otherwise."""
    from app.storage import store
    if store.DATABASE_URL:
        return DbWindow(limit, window_s)
    return SlidingWindow(limit, window_s)

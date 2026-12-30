"""Bounded in-memory cache for photo analysis results.

Uploading the same photo twice used to pay the hosted model twice. Keys are
(model id, sha256 of the image bytes), so switching VLM_MODEL cannot reuse a
different model's answer. Per instance and in memory, like the rate limiter:
a restart forgets the entries and two instances keep their own.
"""
import hashlib
import os
import threading
import time
from collections import OrderedDict

MAX_ENTRIES = max(0, int(os.getenv("ANALYZE_CACHE_MAX", "64")))
TTL_S = max(0.0, float(os.getenv("ANALYZE_CACHE_TTL_S", "86400")))


class AnalysisCache:
    """Least-recently-used entries with an age limit. max_entries=0 disables."""

    def __init__(self, max_entries=MAX_ENTRIES, ttl_s=TTL_S):
        self.max_entries = max(0, int(max_entries))
        self.ttl_s = max(0.0, float(ttl_s))
        self._items = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(model, image_bytes):
        return (model, hashlib.sha256(image_bytes).hexdigest())

    def get(self, key):
        if self.max_entries <= 0:
            return None
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            stored_at, value = item
            if self.ttl_s and time.monotonic() - stored_at > self.ttl_s:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return value

    def put(self, key, value):
        if self.max_entries <= 0:
            return
        with self._lock:
            self._items[key] = (time.monotonic(), value)
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def clear(self):
        with self._lock:
            self._items.clear()

    def __len__(self):
        with self._lock:
            return len(self._items)

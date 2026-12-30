"""Finding and removing uploaded photos that no listing uses any more.

Every /api/analyze upload writes a photo and a thumbnail before anyone
publishes it. Without a sweep those orphan files accumulate forever.
"""
from app.storage import store


def referenced_fids(db):
    """File names still pointed at by a listing's image_url / thumb_url."""
    fids = set()
    listings = db.get("listings", []) if isinstance(db, dict) else []
    for listing in listings:
        for key in ("image_url", "thumb_url"):
            url = listing.get(key)
            if isinstance(url, str) and url:
                fids.add(url.rsplit("/", 1)[-1])
    return fids


def prune_orphans(older_than_s, now=None):
    """Delete unreferenced uploads older than older_than_s. Returns the count."""
    with store.db_lock:
        db = store.load_db()
    return store.prune_images(referenced_fids(db), older_than_s, now=now)

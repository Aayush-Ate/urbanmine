"""Listing lifecycle rules: expiry, duplicate detection, and requested stock.

Pure helpers so the routes stay thin and tests can pin the clock by passing
`now` in. No store access lives here.
"""
from datetime import datetime, timedelta, timezone


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def expiry_for(listing, ttl_days):
    """When this listing expires. A legacy row without expires_at ages from created_at."""
    explicit = _parse_time(listing.get("expires_at"))
    if explicit is not None:
        return explicit
    created = _parse_time(listing.get("created_at"))
    return created + timedelta(days=ttl_days) if created is not None else None


def next_expiry(now, ttl_days):
    return (now + timedelta(days=ttl_days)).isoformat()


def is_expired(listing, now, ttl_days):
    if listing.get("status", "active") != "active":
        return False
    expiry = expiry_for(listing, ttl_days)
    return expiry is not None and expiry <= now


def expire_listings(db, now, ttl_days):
    """Mark active listings past their expiry as expired. True when changed."""
    changed = False
    for listing in db.get("listings", []):
        if listing.get("status", "active") != "active":
            continue
        expiry = expiry_for(listing, ttl_days)
        if expiry is None:
            continue
        if "expires_at" not in listing:
            listing["expires_at"] = expiry.isoformat()
            changed = True
        if expiry <= now:
            listing["status"] = "expired"
            changed = True
    return changed


def _fingerprint(listing):
    bbox = listing.get("bbox")
    return (
        str(listing.get("material", "")).lower(),
        float(listing.get("quantity", 0) or 0),
        str(listing.get("condition", "")).lower(),
        listing.get("lat"),
        listing.get("lng"),
        listing.get("image_url"),
        listing.get("thumb_url"),
        tuple(bbox) if bbox else (),
        (listing.get("title") or "").strip().lower(),
        (listing.get("description") or "").strip().lower(),
    )


def duplicate_listing(listings, candidate, now, ttl_days):
    """Return the active listing this candidate repeats, or None.

    Only listings carrying a photo identity (image_url or bbox) are compared:
    two text-only lots with the same numbers can be genuinely separate piles.
    """
    if not candidate.get("image_url") and not candidate.get("bbox"):
        return None
    wanted = _fingerprint(candidate)
    for existing in listings:
        if existing.get("owner_id") != candidate.get("owner_id"):
            continue
        if existing.get("status", "active") != "active":
            continue
        if is_expired(existing, now, ttl_days):
            continue
        if _fingerprint(existing) == wanted:
            return existing
    return None


def request_quantity(listing, requested):
    """The quantity a request asks for, defaulting to the whole listing."""
    return requested if requested is not None else listing.get("quantity", 0)


def stock_allows(listing, requested):
    """True when the listing can cover the request without overselling."""
    available = float(listing.get("quantity", 0) or 0)
    wanted = float(request_quantity(listing, requested) or 0)
    return wanted > 0 and wanted <= available


def _clean_qty(value):
    value = round(float(value), 4)
    return int(value) if value.is_integer() else value


def take_stock(listing, quantity):
    """Remove quantity from a listing (sale or reservation); sold at zero."""
    available = float(listing.get("quantity", 0) or 0)
    remaining = max(0.0, available - float(quantity or 0))
    listing["quantity"] = _clean_qty(remaining)
    if remaining <= 0:
        listing["status"] = "sold"
    return listing["quantity"]


def give_stock(listing, quantity):
    """Return reserved quantity to a listing, reactivating one that sold out."""
    available = float(listing.get("quantity", 0) or 0)
    restored = available + float(quantity or 0)
    listing["quantity"] = _clean_qty(restored)
    if listing.get("status") == "sold" and restored > 0:
        listing["status"] = "active"
    return listing["quantity"]

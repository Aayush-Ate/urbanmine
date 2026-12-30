# UrbanMine Backend — routes only. The thinking lives in app/core, app/ai, app/storage.
# Run from backend/ with: python -m uvicorn app.main:app --port 8000

import io
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

try:
    from dotenv import load_dotenv
    # Load backend/.env automatically for local uvicorn runs without shell sourcing.
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:
    pass

if os.getenv("LOG_LEVEL"):
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

from fastapi import (
    BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Query, Request, Response,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from app.ai.vision import AnalysisUnavailable, _last_debug, detect_materials, provider_name
from app.auth import (
    RESET_TTL_MIN, VERIFY_TTL_HOURS, clear_email_token, create_access_token, find_user,
    find_user_by_email, find_user_with_token, get_current_user, hash_password, hash_token,
    login_matches, new_email_token, public_profile, public_user, revoke_tokens, set_email_token,
    verify_password,
)
from app.core.bodycap import BodyCapMiddleware
from app.core.catalog import MATERIAL_META
from app.core.listings import (
    duplicate_listing, expire_listings, next_expiry, request_quantity, stock_allows, take_stock,
)
from app.core.mailer import send_email, smtp_configured
from app.core.notifications import (
    new_request as new_request_email,
    payment_confirmed as payment_confirmed_email,
    payment_rejected as payment_rejected_email,
    payment_submitted as payment_submitted_email,
    request_answered as request_answered_email,
    reset_password as reset_password_email,
    verify_email as verify_email_message,
)
from app.core.orders import (
    OrderError, approve_payment, cancel_order, expire_orders, make_order, normalise_reference,
    order_for_request, payment_details, reference_in_use, refund_order, reject_payment,
    release_order_stock, submit_payment,
)
from app.core.ratelimit import SlidingWindow, client_ip, make_window
from app.core.reqlog import RequestLogMiddleware
from app.core.scoring import haversine_km, match_score
from app.core.search import matches_query
from app.schemas import (
    AccountDelete, BuyerRequest, ForgotPassword, ListingConfirm, ListingPatch, LoginRequest,
    MatchRequest, PasswordChange, PaymentSubmit, ProfilePatch, RefundRequest, RegisterRequest,
    ReportCreate, ReportPatch, RequestPatch, ResetPassword, VerifyEmail,
)
from app.storage.cleanup import prune_orphans
from app.storage.images import THUMB_MAX, photo_jpeg
from app.storage.store import (
    DATABASE_URL, UPLOAD_DIR, db_lock, delete_image, load_db, load_image, save_db, save_image,
)

# this is the main app object
# all routes are attached to this
app = FastAPI(title="UrbanMine API")

# 25MB is what the UI promises and plenty for a phone photo the browser has
# already shrunk. Nothing larger is read off the socket.
MAX_UPLOAD_BYTES = int(float(os.getenv("MAX_UPLOAD_MB", "25")) * 1024 * 1024)
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
# The only names this server writes into UPLOAD_DIR (photos and thumbnails).
UPLOAD_FID = re.compile(r"[A-Za-z0-9]{1,40}\.jpg")

# A 25MB upload can be a tiny file with enormous dimensions; decoding it would
# allocate hundreds of MB. Anything above 50 megapixels is refused before PIL
# decodes the pixels.
MAX_IMAGE_PIXELS = 50_000_000

# One browser must not be able to queue twenty analyses. In Postgres mode the
# bucket lives in the shared store row, so every instance enforces one limit;
# in JSON mode it is in memory for this process.
ANALYZE_LIMIT = make_window(limit=int(os.getenv("ANALYZE_PER_MINUTE", "20")), window_s=60)

# Login was unlimited, so a script could try passwords as fast as the socket
# allowed. Ten tries per address and account in five minutes is slow enough to
# make guessing pointless and fast enough that a person who mistyped is fine.
LOGIN_LIMIT = make_window(limit=int(os.getenv("LOGIN_PER_5_MIN", "10")), window_s=300)

# Sign-up costs one PBKDF2 hash and appends a user; unlimited, it is a cheap
# way to burn CPU and fill the users list. Two hundred per address in five
# minutes still stops a loop while leaving shared/NAT addresses and test
# suites well under the cap.
REGISTER_LIMIT = make_window(limit=int(os.getenv("REGISTER_PER_5_MIN", "200")), window_s=300)

# Reset, verification and resend emails cost SMTP quota and can pester an inbox.
EMAIL_LIMIT = make_window(limit=int(os.getenv("EMAIL_PER_5_MIN", "30")), window_s=300)

# Reports are rows in the same document; a cap stops one account flooding it.
REPORT_LIMIT = make_window(limit=int(os.getenv("REPORTS_PER_HOUR", "20")), window_s=3600)

# How long an accepted request's order waits for payment before the reserved
# quantity goes back to the listing. 24 hours by default; 0 disables expiry.
ORDER_PAYMENT_TTL_MIN = float(os.getenv("ORDER_PAYMENT_TTL_MIN", "1440"))

# Active listings older than this are marked expired and hidden from search,
# match and new requests. Owners can renew by PATCHing status back to active.
LISTING_TTL_DAYS = float(os.getenv("LISTING_TTL_DAYS", "30"))

# Uploaded photos nobody ever published are removed once they are this old,
# swept at most once per interval so analyze stays fast. 0 hours disables it.
ORPHAN_UPLOAD_HOURS = float(os.getenv("ORPHAN_UPLOAD_HOURS", "24"))
ORPHAN_PRUNE_INTERVAL_S = float(os.getenv("ORPHAN_PRUNE_INTERVAL_S", "3600"))

# In production the browser calls /api on its own origin (Vercel rewrites it to
# this service), so "*" is only needed for a tunnel or a phone on the LAN.
# Credentials are off on purpose: there are no cookies here, and "*" combined
# with credentials is both unsafe and rejected by browsers anyway.
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
    max_age=600,
)

# Multipart parsing happens before a route runs, so the route's own read cap
# cannot stop an enormous body from being spooled to disk. This refuses any
# /api body over its ceiling first. Analyze gets 2x the upload cap plus room
# for form fields, so the route's own 200 + {error} reply still handles a
# merely oversized photo (the UI reads that field).
app.add_middleware(
    BodyCapMiddleware,
    default_cap=1_000_000,
    overrides={"/api/analyze": MAX_UPLOAD_BYTES * 2 + 1_000_000},
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # This service returns JSON and image bytes, never HTML. These headers stop
    # a browser from MIME-sniffing an upload, framing the API, or forwarding the
    # referrer, and they cost nothing.
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", "geolocation=(self), camera=(self)")
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    if https:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


# Access log + X-Request-ID; enabled text at INFO, quiet unless LOG_LEVEL is set.
app.add_middleware(RequestLogMiddleware)

# the marketplace starts empty. only real listings created by users are saved.
# if the database is down, the app still starts and the error shows in the log


@app.get("/")
def root():
    # a small landing response, so the Space URL is not a bare 404
    return {"name": "UrbanMine API", "docs": "/docs", "health": "/api/health"}


@app.post("/api/auth/register")
def register(payload: RegisterRequest, request: Request, background: BackgroundTasks):
    if not REGISTER_LIMIT.allow(client_ip(request)):
        raise HTTPException(status_code=429,
                            detail="Too many sign-ups from this address. Wait five minutes, then try again.")
    # Hash before taking the lock: PBKDF2 is slow and does not touch the store.
    password_hash = hash_password(payload.password)
    verify_token = new_email_token()
    with db_lock:
        db = load_db()
        if find_user_by_email(db, payload.email):
            raise HTTPException(status_code=409, detail="An account with this email already exists")

        user = {
            "id": str(uuid.uuid4())[:8],
            "name": payload.name,
            "email": payload.email,
            "phone": "",
            "company": "",
            "email_verified": False,
            "token_version": 0,
            "password_hash": password_hash,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        set_email_token(user, "verify", verify_token, VERIFY_TTL_HOURS * 60)
        db["users"].append(user)
        save_db(db)
    subject, body = verify_email_message(user["name"], verify_token)
    background.add_task(send_email, user["email"], subject, body)
    return {"token": create_access_token(user), "user": public_user(user)}


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request):
    # keyed on address AND email: one attacker cannot lock out every account by
    # spraying from one IP, and one account cannot be hammered from many tries.
    if not LOGIN_LIMIT.allow(f"{client_ip(request)}:{payload.email}"):
        raise HTTPException(status_code=429,
                            detail="Too many login attempts. Wait five minutes, then try again.")
    db = load_db()
    user = next((u for u in db["users"] if u.get("email", "").lower() == payload.email), None)
    if not login_matches(payload.password, user):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": create_access_token(user), "user": public_user(user)}


@app.get("/api/auth/me")
def auth_me(user: dict = Depends(get_current_user)):
    return {"user": public_user(user)}


@app.patch("/api/auth/me")
def update_me(p: ProfilePatch, user: dict = Depends(get_current_user)):
    with db_lock:
        db = load_db()
        current = find_user(db, user["id"])
        if not current:
            raise HTTPException(status_code=401, detail="User not found")
        changes = p.model_dump(exclude_none=True)
        for field in ("name", "phone", "company", "upi_id"):
            if field in changes:
                current[field] = changes[field]
        save_db(db)
    return {"user": public_user(current)}


@app.get("/api/users/{uid}")
def get_public_profile(uid: str):
    # Contact card a buyer can open for a seller: no email, no token state.
    db = load_db()
    person = find_user(db, uid)
    if not person:
        raise HTTPException(status_code=404, detail="user not found")
    return {"user": public_profile(person)}


@app.post("/api/auth/change-password")
def change_password(p: PasswordChange, user: dict = Depends(get_current_user)):
    if not verify_password(p.current_password, user.get("password_hash", "")):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    new_hash = hash_password(p.new_password)
    with db_lock:
        db = load_db()
        current = find_user(db, user["id"])
        if not current:
            raise HTTPException(status_code=401, detail="User not found")
        current["password_hash"] = new_hash
        clear_email_token(current, "reset")
        # Every old session is revoked; this response carries the only live one.
        revoke_tokens(current)
        save_db(db)
    return {"token": create_access_token(current), "user": public_user(current)}


@app.post("/api/auth/logout-all")
def logout_all(user: dict = Depends(get_current_user)):
    with db_lock:
        db = load_db()
        current = find_user(db, user["id"])
        if not current:
            raise HTTPException(status_code=401, detail="User not found")
        revoke_tokens(current)
        save_db(db)
    return {"ok": True}


@app.post("/api/auth/forgot-password")
def forgot_password(payload: ForgotPassword, request: Request, background: BackgroundTasks):
    if not EMAIL_LIMIT.allow(f"forgot:{client_ip(request)}:{payload.email}"):
        raise HTTPException(status_code=429,
                            detail="Too many requests. Wait five minutes, then try again.")
    token = new_email_token()
    user = None
    with db_lock:
        db = load_db()
        user = find_user_by_email(db, payload.email)
        if user:
            set_email_token(user, "reset", token, RESET_TTL_MIN)
        # Save even for an unknown email: skipping the write made "no such
        # account" measurably faster and leaked which addresses exist.
        save_db(db)
    # Same 200 either way: the reply must not tell a stranger which emails exist.
    if user:
        subject, body = reset_password_email(user["name"], token)
        background.add_task(send_email, user["email"], subject, body)
    return {"ok": True}


@app.post("/api/auth/reset-password")
def reset_password(payload: ResetPassword, request: Request):
    if not EMAIL_LIMIT.allow(f"reset:{client_ip(request)}"):
        raise HTTPException(status_code=429,
                            detail="Too many requests. Wait five minutes, then try again.")
    token_hash = hash_token(payload.token)
    with db_lock:
        db = load_db()
        target = find_user_with_token(db, "reset", token_hash)
    if not target:
        raise HTTPException(status_code=400, detail="This reset token is invalid or has expired")
    new_hash = hash_password(payload.new_password)
    with db_lock:
        db = load_db()
        target = find_user_with_token(db, "reset", token_hash)
        if not target:
            raise HTTPException(status_code=400, detail="This reset token is invalid or has expired")
        target["password_hash"] = new_hash
        clear_email_token(target, "reset")
        revoke_tokens(target)
        save_db(db)
    return {"ok": True}


@app.post("/api/auth/verify-email")
def verify_email(payload: VerifyEmail, request: Request):
    if not EMAIL_LIMIT.allow(f"verify:{client_ip(request)}"):
        raise HTTPException(status_code=429,
                            detail="Too many requests. Wait five minutes, then try again.")
    token_hash = hash_token(payload.token)
    with db_lock:
        db = load_db()
        user = find_user_with_token(db, "verify", token_hash)
        if not user:
            raise HTTPException(status_code=400,
                                detail="This verification token is invalid or has expired")
        user["email_verified"] = True
        clear_email_token(user, "verify")
        save_db(db)
        result = public_user(user)
    return {"ok": True, "user": result}


@app.post("/api/auth/verify-email/resend")
def resend_verification(request: Request, background: BackgroundTasks,
                        user: dict = Depends(get_current_user)):
    if not EMAIL_LIMIT.allow(f"resend:{client_ip(request)}"):
        raise HTTPException(status_code=429,
                            detail="Too many requests. Wait five minutes, then try again.")
    token = new_email_token()
    with db_lock:
        db = load_db()
        current = find_user(db, user["id"])
        if not current:
            raise HTTPException(status_code=401, detail="User not found")
        if current.get("email_verified"):
            return {"ok": True}
        set_email_token(current, "verify", token, VERIFY_TTL_HOURS * 60)
        save_db(db)
    subject, body = verify_email_message(current["name"], token)
    background.add_task(send_email, current["email"], subject, body)
    return {"ok": True}


@app.delete("/api/auth/me")
def delete_me(payload: AccountDelete, user: dict = Depends(get_current_user)):
    if not verify_password(payload.password, user.get("password_hash", "")):
        raise HTTPException(status_code=400, detail="Password is incorrect")
    uid = user["id"]
    with db_lock:
        db = _fresh_db()
        if not find_user(db, uid):
            raise HTTPException(status_code=401, detail="User not found")
        # Unpaid orders on either side are called off and their reserved stock
        # goes back before the user's listings disappear.
        now = _now()
        for order in db.get("orders", []):
            if order.get("status") == "pending_payment" and (
                    order.get("buyer_id") == uid or order.get("seller_id") == uid):
                cancel_order(order, uid, now)
                release_order_stock(db, order)
        owned = {l["id"] for l in db["listings"] if l.get("owner_id") == uid}
        db["listings"] = [l for l in db["listings"] if l.get("owner_id") != uid]
        db["requests"] = [
            r for r in db["requests"]
            if r.get("listing_id") not in owned
            and r.get("buyer_id") != uid
            and r.get("owner_id") != uid
        ]
        if "reports" in db:
            db["reports"] = [
                rep for rep in db["reports"]
                if rep.get("reporter_id") != uid and rep.get("listing_id") not in owned
            ]
        # Orders deliberately stay: they are the money record of the trade.
        db["users"] = [u for u in db["users"] if u.get("id") != uid]
        save_db(db)
    # Listing photos are left to the orphan sweep, which already runs for uploads.
    return {"deleted": uid}


@app.get("/api/health")
def health():
    # this tells us if the server is alive and how many listings exist
    # store says where the data lives: postgres or json
    with db_lock:
        db = _fresh_db()
    return {
        "status": "ok",
        "store": "postgres" if DATABASE_URL else "json",
        # the hosted model that will read the next photo, or "none"
        "ai": provider_name(),
        "listings": len(db["listings"]),
        "requests": len(db["requests"]),
    }


def _now():
    return datetime.now(timezone.utc)


def _fresh_db():
    """Load the store and sweep expired listings and unpaid orders.

    Must be called inside `with db_lock:`, which is a row-locked transaction in
    Postgres mode, so the sweep and the route's writes commit together.
    """
    db = load_db()
    now = _now()
    listings_changed = expire_listings(db, now, LISTING_TTL_DAYS)
    orders_changed = expire_orders(db, now)
    if listings_changed or orders_changed:
        save_db(db)
    return db


_prune_last = 0.0
_prune_lock = threading.Lock()


def _maybe_prune_orphans():
    """Drop uploads no listing points at any more, at most once per interval."""
    global _prune_last
    if ORPHAN_UPLOAD_HOURS <= 0:
        return
    if time.monotonic() - _prune_last < ORPHAN_PRUNE_INTERVAL_S:
        return
    with _prune_lock:
        if time.monotonic() - _prune_last < ORPHAN_PRUNE_INTERVAL_S:
            return
        _prune_last = time.monotonic()
    try:
        prune_orphans(ORPHAN_UPLOAD_HOURS * 3600)
    except Exception:
        # Housekeeping must never turn a photo upload into a 500.
        logging.getLogger(__name__).warning("orphan upload cleanup failed", exc_info=True)


def _analysis_rejected(error):
    # Shape /api/analyze returns when a photo cannot be read at all. The UI
    # reads `error`, and the test suite pins this contract.
    return {"detections": [], "model": "rejected", "non_construction": [],
            "is_construction_site": True,
            "verification": {"checked": 0, "rejected": 0, "kept": 0},
            "error": error}


@app.post("/api/analyze")
async def analyze(request: Request, background: BackgroundTasks,
                  file: UploadFile = File(...),
                  # optional on purpose: a photo with no point is honest, and the
                  # server must never invent a city for it
                  lat: Optional[float] = Form(None, ge=-90, le=90),
                  lng: Optional[float] = Form(None, ge=-180, le=180),
                  address: str = Form("", max_length=300),
                  # Query flag, not a form field, so the Cloudflare rule that
                  # blocks ?debug=1 at the edge also blocks this surface.
                  debug: bool = Query(False)):
    # This is the one route that can cost money and minutes, so it is limited.
    # Behind a proxy we trust (TRUST_PROXY_HEADERS=1) the socket peer is the
    # proxy, so the key comes from the address header instead — otherwise every
    # user shares one bucket.
    client = client_ip(request)
    if not ANALYZE_LIMIT.allow(client):
        raise HTTPException(status_code=429,
                            detail="Too many photos at once. Wait a minute, then try again.")

    # Type is checked before the body is read, and the read itself is capped, so
    # an enormous upload never lands in memory.
    declared = (file.content_type or "").split(";")[0].strip().lower()
    if declared not in ALLOWED_IMAGE_TYPES:
        return _analysis_rejected("Use a JPG, PNG or WebP photo.")

    # photo comes in here, we save it, run AI, return what materials we found
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        return _analysis_rejected(f"Photo too large ({MAX_UPLOAD_BYTES // (1024 * 1024)}MB max).")

    # PIL is Python Imaging Library
    # it opens images and checks if they are real images
    # we use verify to make sure the file is actually JPG or PNG
    # and not some random file renamed to .jpg
    try:
        from PIL import Image as _PIL
        with _PIL.open(io.BytesIO(raw)) as probe:
            width, height = probe.size
            # a tiny file can still declare giant dimensions; refuse before
            # verify() or photo_jpeg() decodes the pixels into memory
            if width * height > MAX_IMAGE_PIXELS:
                return _analysis_rejected(
                    f"Photo is too large in pixels ({MAX_IMAGE_PIXELS // 1_000_000}MP max)."
                )
            probe.verify()
    except Exception:
        return _analysis_rejected("Not a valid image. Use JPG or PNG.")

    # one bounded JPEG, always .jpg. the browser already shrinks, but a direct
    # API call can send a 25MB photo, and that is what would get stored.
    try:
        photo = photo_jpeg(raw)
    except Exception:
        photo = raw

    # fid is a random id so two photos do not overwrite each other
    fid = f"{uuid.uuid4().hex[:10]}.jpg"
    try:
        (UPLOAD_DIR / fid).write_bytes(photo)
    except OSError:
        # The disk is only a warm cache; Postgres below is the durable copy.
        pass
    # the disk above is just a warm cache. postgres is the real copy,
    # because the host wipes the folder between requests.
    save_image(fid, photo, "image/jpeg")

    # the feed only downloads this small copy. the viewer asks for image_url.
    thumb_url = None
    try:
        thumb = photo_jpeg(photo, THUMB_MAX, 72)
        thumb_fid = f"t{fid}"
        try:
            (UPLOAD_DIR / thumb_fid).write_bytes(thumb)
        except OSError:
            pass
        save_image(thumb_fid, thumb, "image/jpeg")
        thumb_url = f"/uploads/{thumb_fid}"
    except Exception:
        thumb_url = None

    # dets is the list of materials found; model is the engine that read the
    # photo; others is what is not construction; is_site says whether the frame
    # is a site; verification is the checked / rejected / kept counter for the
    # UI. If no engine can read it, say so: an empty list would look like a
    # clean site rather than a failed request.
    try:
        # The hosted call is blocking network I/O; off the event loop so other
        # requests (health, listings) do not freeze behind a 30s model timeout.
        dets, model, others, is_site, verification = await run_in_threadpool(
            detect_materials, raw
        )
    except AnalysisUnavailable as e:
        return JSONResponse(
            status_code=503,
            content={
                "image_url": f"/uploads/{fid}",
                "thumb_url": thumb_url,
                "detections": [],
                "model": "unavailable",
                "non_construction": [],
                "is_construction_site": True,
                "verification": {"checked": 0, "rejected": 0, "kept": 0},
                "error": str(e),
            },
        )

    resp = {
        "image_url": f"/uploads/{fid}",
        "thumb_url": thumb_url,
        "detections": dets,
        "model": model,
        "non_construction": others,
        "is_construction_site": is_site,
        "verification": verification,
    }

    if debug:
        resp["debug"] = _last_debug

    # Run after the response is sent; the task itself is throttled.
    background.add_task(_maybe_prune_orphans)
    return resp


@app.post("/api/listings")
def create_listing(payload: ListingConfirm, user: dict = Depends(get_current_user)):
    # when user clicks confirm on a detection, it becomes a listing here
    # meta has the unit and default price for this material
    # comes from catalog.py MATERIAL_META
    meta = MATERIAL_META.get(payload.material, {"unit": "pcs", "price": 100})

    # whitespace-only fields must not become the listing's title or unit
    title = (payload.title or "").strip()
    unit = (payload.unit or "").strip() or meta["unit"]

    # this is the listing dictionary that gets saved
    listing = {
        "id": str(uuid.uuid4())[:8],
        "owner_id": user["id"],
        "material": payload.material,
        "quantity": payload.quantity,
        "unit": unit,
        "condition": payload.condition,
        "price_per_unit": payload.price_per_unit if payload.price_per_unit is not None else meta.get("price", 100),
        "lat": payload.lat,
        "lng": payload.lng,
        "address": payload.address,
        "contractor": payload.contractor.strip() or user["name"],
        "title": title or f"{payload.material} — {payload.quantity}",
        "description": payload.description,
        "confidence": payload.confidence,
        "status": "active",
        "created_at": _now().isoformat(),
        "image_url": payload.image_url,
        "thumb_url": payload.thumb_url,
        "bbox": payload.bbox,
        "dimensions": payload.dimensions,
        "dimensions_label": payload.dimensions_label,
    }

    with db_lock:
        db = _fresh_db()
        now = _now()
        # a double-tap on Publish used to create two identical listings
        duplicate = duplicate_listing(db["listings"], listing, now, LISTING_TTL_DAYS)
        if duplicate is not None:
            return duplicate
        listing["expires_at"] = next_expiry(now, LISTING_TTL_DAYS)
        # insert at the front so newest listings show first
        db["listings"].insert(0, listing)
        save_db(db)
    return listing


@app.get("/api/listings")
def list_listings(material: Optional[str] = Query(None, max_length=40),
                  condition: Optional[str] = Query(None, max_length=20),
                  q: Optional[str] = Query(None, max_length=100),
                  lat: Optional[float] = Query(None, ge=-90, le=90),
                  lng: Optional[float] = Query(None, ge=-180, le=180),
                  max_distance_km: float = Query(100, gt=0, le=20_000)):
    # get all active listings, filtered and sorted by nearest first
    with db_lock:
        db = _fresh_db()
        listings = list(db["listings"])

    # only show active listings, not deleted or expired ones
    out = [l for l in listings if l.get("status", "active") == "active"]

    # if user picked a material, keep only that material
    if material:
        out = [l for l in out if l["material"].lower() == material.lower()]

    # if user picked a condition, keep only that condition
    if condition:
        out = [l for l in out if l["condition"].lower() == condition.lower()]

    # free text: title, description, material and the catalog's synonyms
    if q:
        out = [l for l in out if matches_query(l, q)]

    # if user gave a location, calculate distance and sort by nearest
    if lat is not None and lng is not None:
        with_dist = []
        # listings with no location cannot be measured. Keep them, listed after
        # the ones we can place, instead of hiding real inventory.
        no_point = []
        for l in out:
            if l.get("lat") is None or l.get("lng") is None:
                no_point.append({**l, "distance_km": None})
                continue
            # haversine_km gives distance between two lat lng points
            d = haversine_km(lat, lng, l["lat"], l["lng"])
            if d <= max_distance_km:
                with_dist.append({**l, "distance_km": round(d, 1)})
        out = sorted(with_dist, key=lambda x: x["distance_km"]) + no_point

    return out


@app.get("/api/listings/{lid}")
def get_listing(lid: str):
    # get one listing by its id
    with db_lock:
        db = _fresh_db()
        for l in db["listings"]:
            if l["id"] == lid:
                return l
    raise HTTPException(status_code=404, detail="listing not found")


@app.patch("/api/listings/{lid}")
def patch_listing(lid: str, p: ListingPatch, user: dict = Depends(get_current_user)):
    # edit a listing: change quantity, condition, price or status
    with db_lock:
        db = _fresh_db()
        for l in db["listings"]:
            if l["id"] == lid:
                if l.get("owner_id") != user["id"]:
                    raise HTTPException(status_code=403, detail="Only the listing owner can edit it")
                # p.model_dump(exclude_none=True) gives only the fields user sent
                changes = p.model_dump(exclude_none=True)
                # a fully accepted lot sits at quantity 0; reactivating it blank
                # would put a 0-unit listing back on the marketplace
                if (changes.get("status") == "active" and "quantity" not in changes
                        and float(l.get("quantity", 0) or 0) <= 0):
                    raise HTTPException(
                        status_code=400,
                        detail="Set a quantity above zero before reactivating this listing",
                    )
                for k, v in changes.items():
                    l[k] = v
                # switching back to active is also how an owner renews an old listing
                if p.status == "active":
                    l["expires_at"] = next_expiry(_now(), LISTING_TTL_DAYS)
                save_db(db)
                return l
    raise HTTPException(status_code=404, detail="listing not found")


@app.delete("/api/listings/{lid}")
def delete_listing(lid: str, user: dict = Depends(get_current_user)):
    # removing a listing also removes its photos, so dead bytes do not pile up
    with db_lock:
        db = _fresh_db()
        listing = next((l for l in db["listings"] if l["id"] == lid), None)
        if not listing:
            raise HTTPException(status_code=404, detail="listing not found")
        if listing.get("owner_id") != user["id"]:
            raise HTTPException(status_code=403, detail="Only the listing owner can delete it")

        # an unpaid order for a listing that is gone can never be completed;
        # cancel it so the buyer does not pay for a deleted lot
        now = _now()
        for order in db.get("orders", []):
            if order.get("listing_id") == lid and order.get("status") == "pending_payment":
                cancel_order(order, user["id"], now)

        db["listings"] = [l for l in db["listings"] if l["id"] != lid]
        # Pending requests for a deleted listing can never be answered; answered
        # ones are order history and stay, with the seller id attached so both
        # sides still see them after the listing is gone.
        kept_requests = []
        for r in db["requests"]:
            if r.get("listing_id") == lid:
                if r.get("status") == "pending":
                    continue
                r.setdefault("owner_id", listing.get("owner_id"))
            kept_requests.append(r)
        db["requests"] = kept_requests

        # two listings can point at the same photo, so only drop a file nothing
        # else uses. Compare whole file names: a substring match let /uploads/xabc.jpg
        # keep /uploads/abc.jpg alive forever.
        for key in ("image_url", "thumb_url"):
            url = listing.get(key)
            if not url:
                continue
            fid = url.rsplit("/", 1)[-1]
            still_used = any(
                (l.get(k) or "").rsplit("/", 1)[-1] == fid
                for l in db["listings"]
                for k in ("image_url", "thumb_url")
            )
            if not still_used:
                delete_image(fid)

        save_db(db)
    return {"deleted": lid}


@app.post("/api/match")
def match(m: MatchRequest):
    # rank listings by how well they match what the buyer wants
    # score is material 40 + quantity 25 + distance 20 + condition 15
    with db_lock:
        db = _fresh_db()
        listings = list(db["listings"])
    scored = []
    for l in listings:
        if l.get("status") != "active":
            continue
        # a different material is not a partial match for this request; before
        # this it still scored 68/100 and filled the results with unrelated lots
        if str(l.get("material", "")).lower() != m.material.lower():
            continue
        # a listing with no coordinates has no distance, so it cannot be scored
        if l.get("lat") is None or l.get("lng") is None:
            continue
        # match_score returns (score, distance)
        score, dist = match_score(l, m.material, m.quantity, m.lat, m.lng, m.condition)
        if dist <= m.max_distance_km:
            scored.append({**l, "match_score": score, "distance_km": dist})
    scored.sort(key=lambda x: -x["match_score"])
    return {"results": scored[:20]}


@app.post("/api/requests")
def create_request(r: BuyerRequest, background: BackgroundTasks,
                   user: dict = Depends(get_current_user)):
    # buyer clicks request material, this creates a pending request
    owner = None
    with db_lock:
        db = _fresh_db()
        listing = next((l for l in db["listings"] if l["id"] == r.listing_id), None)
        if not listing:
            raise HTTPException(status_code=404, detail="listing not found")
        if listing.get("status", "active") != "active":
            raise HTTPException(status_code=400, detail="This listing is no longer available")
        if listing.get("owner_id") == user["id"]:
            raise HTTPException(status_code=400, detail="You cannot request your own listing")
        if not stock_allows(listing, r.quantity):
            raise HTTPException(
                status_code=400,
                detail=f"Only {float(listing.get('quantity', 0)):g} available for this listing",
            )
        # one pending request per buyer per listing; repeated taps or a refreshed
        # form should not queue duplicate handshakes
        if any(x.get("listing_id") == r.listing_id
               and x.get("buyer_id") == user["id"]
               and x.get("status") == "pending"
               for x in db["requests"]):
            raise HTTPException(status_code=409,
                                detail="You already have a pending request for this listing")

        owner = find_user(db, listing.get("owner_id"))
        req = {
            "id": str(uuid.uuid4())[:8],
            "listing_id": r.listing_id,
            "listing_title": listing["title"],
            "contractor": listing.get("contractor"),
            "owner_id": listing.get("owner_id"),
            "buyer_id": user["id"],
            "buyer_name": (r.buyer_name or "").strip() or user["name"],
            "buyer_type": r.buyer_type,
            "quantity": request_quantity(listing, r.quantity),
            "message": r.message,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        db["requests"].insert(0, req)
        save_db(db)
    if owner:
        subject, body = new_request_email(
            owner_name=owner["name"], listing_title=req["listing_title"],
            buyer_name=req["buyer_name"], buyer_type=req["buyer_type"],
            quantity=req["quantity"], message=req["message"],
        )
        background.add_task(send_email, owner["email"], subject, body)
    return req


@app.get("/api/requests")
def list_requests(request: Request, user: dict = Depends(get_current_user)):
    # return requests relevant to the logged-in user (incoming for owned listings, outgoing sent by user)
    # get_current_user already loaded the store for this request; reuse it
    db = getattr(request.state, "db", None) or load_db()
    owned_ids = {l["id"] for l in db["listings"] if l.get("owner_id") == user["id"]}
    out = []
    for r in db["requests"]:
        # owner_id is kept on the request so accepted history survives deletion
        # of the listing it was made against
        if r.get("listing_id") in owned_ids or r.get("owner_id") == user["id"]:
            out.append({**r, "direction": "incoming"})
        elif r.get("buyer_id") == user["id"]:
            out.append({**r, "direction": "outgoing"})
    return out


def _apply_request_acceptance(db, req):
    """Update listing inventory when a buyer request is accepted."""
    listing = next((l for l in db["listings"] if l["id"] == req.get("listing_id")), None)
    if not listing:
        return
    take_stock(listing, request_quantity(listing, req.get("quantity")))


@app.patch("/api/requests/{rid}")
def patch_request(rid: str, p: RequestPatch, background: BackgroundTasks,
                  user: dict = Depends(get_current_user)):
    # contractor accepts or declines a request for a listing they own
    answered = None
    buyer = None
    with db_lock:
        db = _fresh_db()
        for r in db["requests"]:
            if r["id"] != rid:
                continue
            listing = next((l for l in db["listings"] if l["id"] == r.get("listing_id")), None)
            if not listing or listing.get("owner_id") != user["id"]:
                raise HTTPException(status_code=403, detail="Only the listing owner can respond to this request")
            prev_status = r.get("status")
            # Accepted or declined is final. Flipping accepted → declined →
            # accepted re-ran the stock deduction on the same request and
            # silently lost inventory twice.
            if prev_status != "pending" and p.status != prev_status:
                raise HTTPException(status_code=409, detail="This request was already answered")
            if prev_status == "pending" and p.status == "accepted":
                if listing.get("status", "active") != "active":
                    raise HTTPException(status_code=409,
                                        detail="This listing is no longer available")
                # two pending requests can both claim the same pile; the
                # second acceptance must not oversell what is left
                if not stock_allows(listing, r.get("quantity")):
                    raise HTTPException(
                        status_code=409,
                        detail=f"Only {float(listing.get('quantity', 0)):g} left in this listing",
                    )
                accepted_qty = request_quantity(listing, r.get("quantity"))
                _apply_request_acceptance(db, r)
            changed = prev_status == "pending" and p.status in ("accepted", "declined")
            r["status"] = p.status
            if changed and p.status == "accepted":
                # one order per accepted request; accepting twice must not
                # create a second payable order for the same handshake
                orders = db.setdefault("orders", [])
                existing = order_for_request(orders, r.get("id"))
                if existing is None:
                    buyer_user = find_user(db, r.get("buyer_id"))
                    seller_user = find_user(db, listing.get("owner_id")) or user
                    order = make_order(
                        listing, r, buyer_user, seller_user, accepted_qty, _now(),
                        ORDER_PAYMENT_TTL_MIN,
                    )
                    orders.insert(0, order)
                    r["order_id"] = order["id"]
                else:
                    r["order_id"] = existing["id"]
            save_db(db)
            answered = {**r, "direction": "incoming"}
            if changed:
                buyer = find_user(db, r.get("buyer_id"))
            break
    if answered is None:
        raise HTTPException(status_code=404, detail="request not found")
    if buyer and answered.get("status") in ("accepted", "declined"):
        subject, body = request_answered_email(
            buyer_name=answered.get("buyer_name") or buyer["name"],
            listing_title=answered.get("listing_title", ""),
            status=answered["status"], seller_name=user["name"],
            seller_company=user.get("company", ""), seller_phone=user.get("phone", ""),
        )
        background.add_task(send_email, buyer["email"], subject, body)
    return answered


@app.delete("/api/requests/{rid}")
def cancel_request(rid: str, user: dict = Depends(get_current_user)):
    # buyer withdraws a request only while it is still unanswered
    with db_lock:
        db = _fresh_db()
        req = next((r for r in db["requests"] if r["id"] == rid), None)
        if not req:
            raise HTTPException(status_code=404, detail="request not found")
        if req.get("buyer_id") != user["id"]:
            raise HTTPException(status_code=403, detail="Only the buyer can cancel this request")
        if req.get("status") != "pending":
            raise HTTPException(status_code=409, detail="This request was already answered")
        db["requests"] = [r for r in db["requests"] if r["id"] != rid]
        save_db(db)
    return {"deleted": rid}


# ------------------------------------------------------------------- orders

def _render_order(order, db, viewer_id):
    seller = find_user(db, order.get("seller_id"))
    out = {**order, "payment": payment_details(order, seller)}
    if viewer_id == order.get("buyer_id"):
        out["direction"] = "buyer"
    elif viewer_id == order.get("seller_id"):
        out["direction"] = "seller"
    return out


def _find_order(db, oid):
    return next((o for o in db.get("orders", []) if o.get("id") == oid), None)


def _order_participant(order, user):
    return user["id"] in (order.get("buyer_id"), order.get("seller_id"))


@app.get("/api/orders")
def list_orders(status: Optional[str] = Query(
        None, pattern="^(pending_payment|payment_review|paid|cancelled|expired|refunded)$"),
        user: dict = Depends(get_current_user)):
    with db_lock:
        db = _fresh_db()
        orders = [o for o in db.get("orders", []) if _order_participant(o, user)]
        if status:
            orders = [o for o in orders if o.get("status") == status]
        return [_render_order(o, db, user["id"]) for o in orders]


@app.get("/api/orders/{oid}")
def get_order(oid: str, user: dict = Depends(get_current_user)):
    with db_lock:
        db = _fresh_db()
        order = _find_order(db, oid)
        if not order:
            raise HTTPException(status_code=404, detail="order not found")
        if not _order_participant(order, user):
            raise HTTPException(status_code=403, detail="Only the buyer or seller can view this order")
        return _render_order(order, db, user["id"])


@app.post("/api/orders/{oid}/pay")
def submit_order_payment(oid: str, payload: PaymentSubmit, background: BackgroundTasks,
                         user: dict = Depends(get_current_user)):
    reference = normalise_reference(payload.reference)
    seller = None
    changed = False
    with db_lock:
        db = _fresh_db()
        order = _find_order(db, oid)
        if not order:
            raise HTTPException(status_code=404, detail="order not found")
        if order.get("buyer_id") != user["id"]:
            raise HTTPException(status_code=403, detail="Only the buyer can submit payment for this order")
        if reference_in_use(db.get("orders", []), reference, exclude_id=oid):
            raise HTTPException(status_code=409, detail="That payment reference is already used by another order")
        try:
            changed = submit_payment(order, reference, _now())
        except OrderError as e:
            raise HTTPException(status_code=409, detail=str(e))
        if changed:
            save_db(db)
            seller = find_user(db, order.get("seller_id"))
        rendered = _render_order(order, db, user["id"])
    if changed and seller and seller.get("email"):
        subject, body = payment_submitted_email(
            seller.get("name") or "Seller", order.get("listing_title", ""),
            order.get("buyer_name", ""), order["id"], reference,
        )
        background.add_task(send_email, seller["email"], subject, body)
    return rendered


@app.post("/api/orders/{oid}/approve-payment")
def approve_order_payment(oid: str, background: BackgroundTasks,
                          user: dict = Depends(get_current_user)):
    buyer = None
    changed = False
    with db_lock:
        db = _fresh_db()
        order = _find_order(db, oid)
        if not order:
            raise HTTPException(status_code=404, detail="order not found")
        if order.get("seller_id") != user["id"]:
            raise HTTPException(status_code=403, detail="Only the seller can approve payment")
        try:
            changed = approve_payment(order, _now())
        except OrderError as e:
            raise HTTPException(status_code=409, detail=str(e))
        if changed:
            save_db(db)
            buyer = find_user(db, order.get("buyer_id"))
        rendered = _render_order(order, db, user["id"])
    if changed and buyer and buyer.get("email"):
        subject, body = payment_confirmed_email(
            buyer.get("name") or order.get("buyer_name", ""),
            order.get("listing_title", ""), order["id"],
        )
        background.add_task(send_email, buyer["email"], subject, body)
    return rendered


@app.post("/api/orders/{oid}/reject-payment")
def reject_order_payment(oid: str, background: BackgroundTasks,
                         user: dict = Depends(get_current_user)):
    buyer = None
    rejected_ref = ""
    with db_lock:
        db = _fresh_db()
        order = _find_order(db, oid)
        if not order:
            raise HTTPException(status_code=404, detail="order not found")
        if order.get("seller_id") != user["id"]:
            raise HTTPException(status_code=403, detail="Only the seller can reject payment")
        rejected_ref = order.get("payment_reference") or ""
        try:
            changed = reject_payment(order, _now(), ORDER_PAYMENT_TTL_MIN)
        except OrderError as e:
            raise HTTPException(status_code=409, detail=str(e))
        if changed:
            save_db(db)
            buyer = find_user(db, order.get("buyer_id"))
        rendered = _render_order(order, db, user["id"])
    if changed and buyer and buyer.get("email"):
        subject, body = payment_rejected_email(
            buyer.get("name") or order.get("buyer_name", ""),
            order.get("listing_title", ""), order["id"], rejected_ref,
        )
        background.add_task(send_email, buyer["email"], subject, body)
    return rendered


@app.post("/api/orders/{oid}/cancel")
def cancel_order_route(oid: str, user: dict = Depends(get_current_user)):
    with db_lock:
        db = _fresh_db()
        order = _find_order(db, oid)
        if not order:
            raise HTTPException(status_code=404, detail="order not found")
        if not _order_participant(order, user):
            raise HTTPException(status_code=403, detail="Only the buyer or seller can cancel this order")
        try:
            changed = cancel_order(order, user["id"], _now())
        except OrderError as e:
            raise HTTPException(status_code=409, detail=str(e))
        if changed:
            # returning the reserved stock once is the whole point of cancel
            release_order_stock(db, order)
            save_db(db)
        return _render_order(order, db, user["id"])


@app.post("/api/orders/{oid}/refund")
def refund_order_route(oid: str, payload: RefundRequest, user: dict = Depends(get_current_user)):
    with db_lock:
        db = _fresh_db()
        order = _find_order(db, oid)
        if not order:
            raise HTTPException(status_code=404, detail="order not found")
        if order.get("seller_id") != user["id"]:
            raise HTTPException(status_code=403, detail="Only the seller can refund this order")
        try:
            changed = refund_order(order, _now(), restock=payload.restock)
        except OrderError as e:
            raise HTTPException(status_code=409, detail=str(e))
        if changed:
            if payload.restock:
                release_order_stock(db, order)
            save_db(db)
        return _render_order(order, db, user["id"])


@app.get("/api/materials")
def materials():
    # return all 16 materials so frontend can show them in dropdowns
    return [{"name": k, **v} for k, v in MATERIAL_META.items()]


# ---------------------------------------------------------------- moderation

def _is_admin(user: dict) -> bool:
    admins = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
    if user.get("email", "").lower() not in admins:
        return False
    # With a mail server configured, an admin address must be verified first:
    # otherwise anyone could sign up with that address and take the role.
    # Without SMTP nobody could verify, so the env list is the whole gate.
    return bool(user.get("email_verified")) or not smtp_configured()


@app.post("/api/listings/{lid}/reports")
def create_report(lid: str, payload: ReportCreate, user: dict = Depends(get_current_user)):
    if not REPORT_LIMIT.allow(user["id"]):
        raise HTTPException(status_code=429,
                            detail="Too many reports. Wait an hour, then try again.")
    with db_lock:
        db = _fresh_db()
        listing = next((l for l in db["listings"] if l["id"] == lid), None)
        if not listing:
            raise HTTPException(status_code=404, detail="listing not found")
        if listing.get("owner_id") == user["id"]:
            raise HTTPException(status_code=400, detail="You cannot report your own listing")
        reports = db.get("reports", [])
        if any(rep.get("listing_id") == lid and rep.get("reporter_id") == user["id"]
               and rep.get("status") == "open" for rep in reports):
            raise HTTPException(status_code=409, detail="You already reported this listing")
        report = {
            "id": str(uuid.uuid4())[:8],
            "listing_id": lid,
            "listing_title": listing.get("title", ""),
            "reporter_id": user["id"],
            "reporter_name": user["name"],
            "reason": payload.reason,
            "message": payload.message.strip(),
            "status": "open",
            "created_at": _now().isoformat(),
        }
        db.setdefault("reports", []).insert(0, report)
        save_db(db)
    return report


@app.get("/api/admin/reports")
def admin_list_reports(status: Optional[str] = Query(None, pattern="^(open|resolved|dismissed)$"),
                       user: dict = Depends(get_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin access required")
    db = load_db()
    reports = db.get("reports", [])
    if status:
        reports = [r for r in reports if r.get("status") == status]
    return reports


@app.patch("/api/admin/reports/{rid}")
def admin_patch_report(rid: str, p: ReportPatch, user: dict = Depends(get_current_user)):
    if not _is_admin(user):
        raise HTTPException(status_code=403, detail="Admin access required")
    with db_lock:
        db = load_db()
        report = next((r for r in db.get("reports", []) if r.get("id") == rid), None)
        if not report:
            raise HTTPException(status_code=404, detail="report not found")
        report["status"] = p.status
        if p.status == "open":
            report.pop("resolved_by", None)
            report.pop("resolved_at", None)
        else:
            report["resolved_by"] = user["id"]
            report["resolved_at"] = _now().isoformat()
        if p.hide_listing:
            listing = next((l for l in db["listings"]
                            if l["id"] == report.get("listing_id")), None)
            if listing:
                # draft is hidden from marketplace, match and new requests
                listing["status"] = "draft"
                report["action"] = "listing_hidden"
        save_db(db)
    return report


# this serves photos at /uploads/filename.
# disk first (fast, warm instance), then postgres (survives a cold start).
@app.get("/uploads/{fid}")
def upload(fid: str):
    # Only files this server wrote: an upload id and .jpg. Before this, any
    # file in UPLOAD_DIR (a stray .txt, a dotfile) was served by name.
    if not UPLOAD_FID.fullmatch(fid):
        raise HTTPException(status_code=404, detail="image not found")

    # a random fid never changes content, so the browser can keep it for good
    cache = {"Cache-Control": "public, max-age=31536000, immutable"}

    path = UPLOAD_DIR / fid
    if path.exists():
        return FileResponse(path, headers=cache)

    raw, ctype = load_image(fid)
    if not raw:
        raise HTTPException(status_code=404, detail="image not found")
    return Response(content=raw, media_type=ctype or "image/jpeg", headers=cache)

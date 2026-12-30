"""Password hashing and JWT authentication helpers.

Users live in store.py (`data["users"]`). Passwords use stdlib PBKDF2-HMAC-SHA256
with a per-user random salt; tokens are HS256 JWTs signed via PyJWT.
"""
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.storage.store import load_db

PBKDF2_ITERATIONS = 200_000
TOKEN_TTL_DAYS = 7
JWT_ALG = "HS256"

# How long an emailed single-use token stays valid.
RESET_TTL_MIN = float(os.getenv("PASSWORD_RESET_TTL_MIN", "30"))
VERIFY_TTL_HOURS = float(os.getenv("EMAIL_VERIFY_TTL_HOURS", "24"))

_bearer = HTTPBearer(auto_error=False)

# WHY no fixed fallback key: a constant in the source is a public key. Anyone
# who reads the repo could sign a token for any user id and take the account
# over. Without JWT_SECRET we mint a random key per process instead: sessions
# do not survive a restart, which is a loud reason to set the variable, and no
# attacker can guess the key.
_RUNTIME_SECRET: Optional[str] = None


def _jwt_secret() -> str:
    configured = (os.getenv("JWT_SECRET") or "").strip()
    if configured:
        return configured
    global _RUNTIME_SECRET
    if _RUNTIME_SECRET is None:
        _RUNTIME_SECRET = secrets.token_urlsafe(48)
        logging.getLogger(__name__).warning(
            "JWT_SECRET is not set: signing with a random key, so every login "
            "dies on restart. Set JWT_SECRET before deploying."
        )
    return _RUNTIME_SECRET


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iters_str, salt_hex, digest_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iters = int(iters_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(actual, expected)


# An unknown email must take as long to reject as a wrong password, or the
# response time tells an attacker which addresses have accounts. This is a
# PBKDF2 hash of a throwaway string and is never accepted for a real user.
_DUMMY_HASH = (
    "pbkdf2_sha256$200000$87f11353f87c8feeb062e226afc9661c$"
    "e10265f601aae6f508b04b99e577de2ce7a2ba050e27cec9e60972cce3ea39ec"
)


def login_matches(password: str, user: Optional[dict]) -> bool:
    stored = (user or {}).get("password_hash") or _DUMMY_HASH
    matched = verify_password(password, stored)
    return user is not None and matched


def create_access_token(user: dict) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user["id"],
        "email": user["email"],
        "name": user["name"],
        # Bumped by password change / logout-all; older tokens stop matching.
        "ver": int(user.get("token_version", 0)),
        "iat": now,
        "exp": now + timedelta(days=TOKEN_TTL_DAYS),
    }
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALG)


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALG])


def revoke_tokens(user: dict) -> int:
    """Invalidate every token already issued to this user."""
    user["token_version"] = int(user.get("token_version", 0)) + 1
    return user["token_version"]


def new_email_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    # Only the hash is stored: a leaked data.json cannot be turned into a reset.
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def expiry_after(minutes: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _not_expired(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when > datetime.now(timezone.utc)


def set_email_token(user: dict, kind: str, token: str, minutes: float) -> None:
    """Store a single-use hashed token (`verify` or `reset`) with an expiry."""
    user[f"{kind}_token_hash"] = hash_token(token)
    user[f"{kind}_expires_at"] = expiry_after(minutes)


def clear_email_token(user: dict, kind: str) -> None:
    user.pop(f"{kind}_token_hash", None)
    user.pop(f"{kind}_expires_at", None)


def token_matches(user: dict, token_hash: str, kind: str) -> bool:
    stored = user.get(f"{kind}_token_hash")
    if not isinstance(stored, str) or not stored:
        return False
    if not _not_expired(user.get(f"{kind}_expires_at")):
        return False
    return hmac.compare_digest(stored, token_hash)


def find_user(db: dict, uid: str):
    return next((u for u in db.get("users", []) if u.get("id") == uid), None)


def find_user_by_email(db: dict, email: str):
    wanted = (email or "").strip().lower()
    return next((u for u in db.get("users", []) if u.get("email", "").lower() == wanted), None)


def find_user_with_token(db: dict, kind: str, token_hash: str):
    for user in db.get("users", []):
        if token_matches(user, token_hash, kind):
            return user
    return None


def public_user(user: dict) -> dict:
    return {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "phone": user.get("phone", ""),
        "company": user.get("company", ""),
        "upi_id": user.get("upi_id", ""),
        "email_verified": bool(user.get("email_verified", False)),
    }


def public_profile(user: dict) -> dict:
    # Public view: never exposes the account email or any token state.
    return {
        "id": user["id"],
        "name": user["name"],
        "company": user.get("company", ""),
        "phone": user.get("phone", ""),
        "email_verified": bool(user.get("email_verified", False)),
    }


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> dict:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    uid = payload.get("sub")
    if not uid:
        raise HTTPException(status_code=401, detail="Invalid token")

    db = load_db()
    user = find_user(db, uid)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    # A password change or logout-all bumps token_version; old tokens die here.
    if int(payload.get("ver", 0)) != int(user.get("token_version", 0)):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    # A read-only route can reuse this snapshot instead of reading the store a
    # second time in the same request.
    request.state.db = db
    return user

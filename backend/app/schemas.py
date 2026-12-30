"""The shapes of JSON going in and out.

FastAPI checks requests against these before our code runs. Wrong types get a
422 response, not a crash.

Anything that later becomes a file path, a price, or a map coordinate is bounded
here, so a route can trust what it receives. The URL rule matters most: the app
used to accept any string in image_url, and DELETE took the last path segment of
that string and passed it to a file unlink.
"""
import math
import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.core.catalog import MATERIAL_META

CONDITIONS = Literal["Excellent", "Good", "Fair", "Poor"]
LISTING_STATUS = Literal["active", "sold", "draft"]
REQUEST_STATUS = Literal["pending", "accepted", "declined"]

# Only files this server wrote look like this: an upload id and .jpg. Anything
# else in image_url is dropped rather than stored.
UPLOAD_URL = re.compile(r"^/uploads/[A-Za-z0-9]{1,40}\.jpg$")

MAX_QUANTITY = 10_000_000
MAX_PRICE = 10_000_000
# Measurements from the photo ruler: millimetres, kilograms or piece counts.
# 10 km / 10,000 tonnes is far past any real lot; above it is a typo.
MAX_DIM_VALUE = 10_000_000
DIM_KEYS = ("length_mm", "width_mm", "height_mm", "kg", "pieces")

_KNOWN_MATERIALS = {name.lower(): name for name in MATERIAL_META}


def _canonical_material(value):
    return _KNOWN_MATERIALS.get((value or "").strip().lower())


def _upload_url(value):
    if value in (None, ""):
        return None
    if isinstance(value, str) and UPLOAD_URL.match(value):
        return value
    return None


class ListingConfirm(BaseModel):
    material: str = Field(min_length=1, max_length=40)
    # a zero or negative lot is not a lot, and a negative price is a refund
    quantity: float = Field(gt=0, le=MAX_QUANTITY)
    unit: Optional[str] = Field(default=None, max_length=20)
    condition: CONDITIONS = "Good"
    price_per_unit: Optional[float] = Field(default=None, ge=0, le=MAX_PRICE)
    # no default point: a listing with no location is honest,
    # a listing pinned to Bengaluru centre when nobody said so is not
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    address: str = Field(default="", max_length=300)
    contractor: str = Field(default="", max_length=120)
    title: Optional[str] = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=2000)
    confidence: Optional[float] = Field(default=None, ge=0, le=1)
    image_url: Optional[str] = None
    # small copy for the feed; image_url is only fetched when someone opens it
    thumb_url: Optional[str] = None
    bbox: Optional[list[float]] = None
    # measured size in millimetres (weight in kg, count in pieces) plus a label
    dimensions: Optional[dict] = None
    dimensions_label: Optional[str] = Field(default=None, max_length=120)

    @field_validator("material")
    @classmethod
    def material_is_known(cls, v):
        # A material outside the catalog has no unit or price; main.py used to
        # fall back to "pcs / ₹100" and store whatever string was sent.
        canonical = _canonical_material(v)
        if canonical is None:
            raise ValueError("Unknown material")
        return canonical

    @field_validator("image_url", "thumb_url")
    @classmethod
    def only_our_uploads(cls, v):
        return _upload_url(v)

    @field_validator("bbox")
    @classmethod
    def box_is_normalized(cls, v):
        # the browser crops the listing photo with these four numbers, so a
        # malformed box has to become "no box" instead of a wrong crop
        if v is None:
            return None
        if len(v) != 4:
            return None
        try:
            x1, y1, x2, y2 = (float(x) for x in v)
        except (TypeError, ValueError):
            return None
        if not all(math.isfinite(x) and 0.0 <= x <= 1.0 for x in (x1, y1, x2, y2)):
            return None
        if x2 <= x1 or y2 <= y1:
            return None
        return [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)]

    @field_validator("dimensions")
    @classmethod
    def dimensions_are_measurements(cls, v):
        # The listing card draws these numbers as feet/kg/pieces; a junk key or
        # NaN would turn into "NaN ft" on a real listing. Keep known fields only.
        if not isinstance(v, dict):
            return None
        clean = {}
        for key in DIM_KEYS:
            if key not in v:
                continue
            try:
                num = float(v[key])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(num) or num <= 0 or num > MAX_DIM_VALUE:
                continue
            clean[key] = int(num) if key == "pieces" and num.is_integer() else num
        return clean or None


class ListingPatch(BaseModel):
    quantity: Optional[float] = Field(default=None, gt=0, le=MAX_QUANTITY)
    condition: Optional[CONDITIONS] = None
    price_per_unit: Optional[float] = Field(default=None, ge=0, le=MAX_PRICE)
    status: Optional[LISTING_STATUS] = None
    title: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)
    address: Optional[str] = Field(default=None, max_length=300)

    @field_validator("title")
    @classmethod
    def clean_title(cls, v):
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Title cannot be blank")
        return cleaned

    @field_validator("description", "address")
    @classmethod
    def clean_text(cls, v):
        return v.strip() if isinstance(v, str) else v


class MatchRequest(BaseModel):
    material: str = Field(min_length=1, max_length=40)
    quantity: float = Field(default=100, gt=0, le=MAX_QUANTITY)
    # required: ranking around a city the buyer never named is worse than an error
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    condition: Optional[CONDITIONS] = None
    max_distance_km: float = Field(default=50, gt=0, le=20_000)

    @field_validator("material")
    @classmethod
    def material_is_known(cls, v):
        canonical = _canonical_material(v)
        if canonical is None:
            raise ValueError("Unknown material")
        return canonical


class BuyerRequest(BaseModel):
    listing_id: str = Field(min_length=1, max_length=40)
    buyer_name: Optional[str] = Field(default=None, max_length=80)
    buyer_type: str = Field(default="Architect", max_length=40)
    quantity: Optional[float] = Field(default=None, gt=0, le=MAX_QUANTITY)
    message: str = Field(default="", max_length=1000)


class RequestPatch(BaseModel):
    status: REQUEST_STATUS


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v):
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name is required")
        return cleaned

    @field_validator("email")
    @classmethod
    def clean_email(cls, v):
        cleaned = v.strip().lower()
        if not EMAIL_RE.match(cleaned):
            raise ValueError("Enter a valid email address")
        return cleaned


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v):
        return v.strip().lower()


PHONE_RE = re.compile(r"^\+?[0-9()\- ]{6,20}$")
UPI_VPA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{1,63}@[A-Za-z][A-Za-z0-9]{1,63}$")
UPI_REFERENCE_RE = re.compile(r"^[A-Za-z0-9]{6,40}$")


class ProfilePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    phone: Optional[str] = Field(default=None, max_length=20)
    company: Optional[str] = Field(default=None, max_length=120)
    # Seller's UPI VPA, shown only in orders to the buyer paying it.
    upi_id: Optional[str] = Field(default=None, max_length=100)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v):
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name is required")
        return cleaned

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, v):
        if v is None:
            return None
        cleaned = v.strip()
        if cleaned == "":
            return ""
        if not PHONE_RE.match(cleaned):
            raise ValueError("Enter a valid phone number")
        return cleaned

    @field_validator("company")
    @classmethod
    def clean_company(cls, v):
        return v.strip() if isinstance(v, str) else v

    @field_validator("upi_id")
    @classmethod
    def clean_upi_id(cls, v):
        if v is None:
            return None
        cleaned = v.strip()
        if cleaned == "":
            return ""
        if not UPI_VPA_RE.match(cleaned):
            raise ValueError("Enter a valid UPI ID like name@bank")
        return cleaned


class PaymentSubmit(BaseModel):
    reference: str = Field(min_length=6, max_length=40)

    @field_validator("reference")
    @classmethod
    def clean_reference(cls, v):
        cleaned = v.strip().upper()
        if not UPI_REFERENCE_RE.match(cleaned):
            raise ValueError("Enter the UPI reference (UTR), letters and digits only")
        return cleaned


class RefundRequest(BaseModel):
    restock: bool = False


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class ForgotPassword(BaseModel):
    email: str = Field(min_length=3, max_length=160)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v):
        cleaned = v.strip().lower()
        if not EMAIL_RE.match(cleaned):
            raise ValueError("Enter a valid email address")
        return cleaned


class ResetPassword(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=8, max_length=128)


class VerifyEmail(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class AccountDelete(BaseModel):
    password: str = Field(min_length=1, max_length=128)


REPORT_REASONS = Literal["spam", "misleading", "unsafe", "unavailable", "other"]
REPORT_STATUSES = Literal["open", "resolved", "dismissed"]


class ReportCreate(BaseModel):
    reason: REPORT_REASONS = "other"
    message: str = Field(default="", max_length=500)


class ReportPatch(BaseModel):
    status: REPORT_STATUSES
    hide_listing: bool = False

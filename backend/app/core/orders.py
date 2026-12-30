"""Orders, UPI payment details and the money state machine.

Pure helpers over plain dicts: the routes pass `now` in and do the store I/O.
The UPI deep-link layout and the customer-submitted UTR review flow follow the
open-source PayFlow UPI gateway (https://github.com/pawan941394/payflow-upi-payment-gateway,
MIT, Copyright (c) 2026 Pawan Kumar) and use only the standard NPCI `upi://pay` URI,
so no gateway dependency or API key is needed.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote, urlencode

from app.core.listings import give_stock

ORDER_OPEN = ("pending_payment", "payment_review")


class OrderError(ValueError):
    """A transition that the order's current status does not allow."""


def new_order_id():
    return "UM" + uuid.uuid4().hex[:10].upper()


def total_paise(quantity, price_per_unit):
    """Server-side total in integer paise; never trusts a client amount."""
    qty = Decimal(str(quantity if quantity is not None else 0))
    price = Decimal(str(price_per_unit if price_per_unit is not None else 0))
    return int((qty * price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_paise(paise):
    return f"{Decimal(int(paise or 0)) / Decimal(100):.2f}"


def upi_uri(vpa, payee_name, amount_paise, order_ref, note=None):
    """A standard UPI deep link: upi://pay?pa=...&pn=...&am=...&cu=INR&tr=...&tn=..."""
    if not vpa:
        return None
    params = {
        "pa": str(vpa),
        "pn": str(payee_name or "UrbanMine"),
        "am": format_paise(amount_paise),
        "cu": "INR",
        "tr": str(order_ref or ""),
        "tn": (note or f"UrbanMine order {order_ref}")[:50],
    }
    return "upi://pay?" + urlencode(params, quote_via=quote, safe="")


def payment_details(order, seller):
    seller = seller or {}
    vpa = (seller.get("upi_id") or "").strip()
    payee_name = (seller.get("company") or seller.get("name") or "UrbanMine").strip()
    amount_paise = int(order.get("total_paise") or 0)
    open_order = order.get("status") in ORDER_OPEN
    return {
        "method": "upi",
        "currency": order.get("currency", "INR"),
        "amount_paise": amount_paise,
        "amount": format_paise(amount_paise),
        "payee_vpa": vpa,
        "payee_name": payee_name,
        "transaction_ref": order.get("id"),
        "upi_uri": upi_uri(vpa, payee_name, amount_paise, order.get("id")) if (open_order and vpa) else None,
        "ready": bool(open_order and vpa),
    }


def normalise_reference(value):
    return (value or "").strip().upper()


def reference_in_use(orders, reference, exclude_id=None):
    """True when another order already carries this UPI reference."""
    wanted = normalise_reference(reference)
    if not wanted:
        return False
    for order in orders or []:
        if order.get("id") == exclude_id:
            continue
        if normalise_reference(order.get("payment_reference")) == wanted:
            return True
    return False


def order_for_request(orders, request_id):
    return next((o for o in orders or [] if o.get("request_id") == request_id), None)


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _transition(order, status, now, **fields):
    order["status"] = status
    order["updated_at"] = now.isoformat()
    order.update(fields)
    order.setdefault("history", []).append({"status": status, "at": now.isoformat()})


def make_order(listing, request, buyer, seller, quantity, now, ttl_minutes):
    stamp = now.isoformat()
    unit_price = listing.get("price_per_unit")
    unit_price = unit_price if unit_price is not None else 0
    order = {
        "id": new_order_id(),
        "request_id": request.get("id"),
        "listing_id": listing.get("id"),
        "listing_title": listing.get("title") or "",
        "material": listing.get("material") or "",
        "unit": listing.get("unit") or "",
        "quantity": quantity,
        "unit_price": unit_price,
        "currency": "INR",
        "total_paise": total_paise(quantity, unit_price),
        "buyer_id": request.get("buyer_id") or (buyer or {}).get("id"),
        "buyer_name": request.get("buyer_name") or (buyer or {}).get("name") or "",
        "seller_id": listing.get("owner_id"),
        "seller_name": (seller or {}).get("name") or listing.get("contractor") or "",
        "status": "pending_payment",
        "payment_method": "upi",
        "payment_reference": None,
        "created_at": stamp,
        "updated_at": stamp,
        "expires_at": ((now + timedelta(minutes=ttl_minutes)).isoformat()
                       if ttl_minutes and ttl_minutes > 0 else None),
        "history": [{"status": "pending_payment", "at": stamp}],
    }
    return order


def release_order_stock(db, order):
    """Give a reserved quantity back to its listing, where the listing still exists."""
    listing = next((l for l in db.get("listings", []) if l.get("id") == order.get("listing_id")), None)
    if listing is None:
        return False
    give_stock(listing, order.get("quantity", 0))
    order["stock_released"] = True
    return True


def expire_orders(db, now):
    """Expire unpaid orders past their window and return the stock. True if changed."""
    changed = False
    for order in db.get("orders", []) or []:
        if order.get("status") != "pending_payment":
            continue
        expires = _parse_time(order.get("expires_at"))
        if expires is None or expires > now:
            continue
        _transition(order, "expired", now, expired_at=now.isoformat())
        release_order_stock(db, order)
        changed = True
    return changed


def submit_payment(order, reference, now):
    """Buyer says they paid: pending_payment -> payment_review. Idempotent on same ref."""
    reference = normalise_reference(reference)
    if order.get("status") == "payment_review":
        if normalise_reference(order.get("payment_reference")) == reference:
            return False
        raise OrderError("A different payment reference was already submitted for this order")
    if order.get("status") != "pending_payment":
        raise OrderError("This order is not awaiting payment")
    _transition(order, "payment_review", now,
                payment_reference=reference, submitted_at=now.isoformat())
    return True


def approve_payment(order, now):
    """Seller confirms the reference in their bank app: payment_review -> paid."""
    if order.get("status") == "paid":
        return False
    if order.get("status") != "payment_review":
        raise OrderError("No payment is awaiting approval")
    _transition(order, "paid", now, paid_at=now.isoformat())
    return True


def reject_payment(order, now, ttl_minutes):
    """Seller did not see the credit: back to pending_payment with a fresh window."""
    if order.get("status") != "payment_review":
        raise OrderError("No payment is awaiting review")
    rejected = order.get("payment_reference")
    if rejected:
        order["rejected_references"] = [*order.get("rejected_references", []), rejected]
    _transition(order, "pending_payment", now,
                payment_reference=None,
                expires_at=((now + timedelta(minutes=ttl_minutes)).isoformat()
                            if ttl_minutes and ttl_minutes > 0 else None))
    return True


def cancel_order(order, actor_id, now):
    """Buyer or seller calls off an unpaid order. Idempotent once cancelled."""
    if order.get("status") == "cancelled":
        return False
    if order.get("status") != "pending_payment":
        raise OrderError("Only an unpaid order can be cancelled")
    _transition(order, "cancelled", now,
                cancelled_by=actor_id, cancelled_at=now.isoformat())
    return True


def refund_order(order, now, restock=False):
    """Seller marks a paid order refunded; restock is optional and one-shot."""
    if order.get("status") == "refunded":
        return False
    if order.get("status") != "paid":
        raise OrderError("Only a paid order can be refunded")
    _transition(order, "refunded", now,
                refunded_at=now.isoformat(), restocked=bool(restock))
    return True

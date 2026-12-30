"""Plain-text email wording for account and request events.

Pure string builders: no I/O, no HTML. main.py sends the pairs through
app.core.mailer; tests pin the tokens and details that must appear.
"""


def verify_email(name, token):
    subject = "Verify your UrbanMine email"
    body = (
        f"Hi {name},\n\n"
        "Confirm this email address for your UrbanMine account.\n\n"
        f"Token: {token}\n\n"
        "The token is single-use and expires soon. If you did not create this "
        "account, ignore this email.\n"
    )
    return subject, body


def reset_password(name, token):
    subject = "Reset your UrbanMine password"
    body = (
        f"Hi {name},\n\n"
        "Someone asked to reset the password for this UrbanMine account.\n\n"
        f"Token: {token}\n\n"
        "The token is single-use and expires soon. If you did not ask for this, "
        "ignore the email and your password stays the same.\n"
    )
    return subject, body


def new_request(owner_name, listing_title, buyer_name, buyer_type, quantity, message):
    subject = f"New request for {listing_title}"
    note = (message or "").strip() or "(no message)"
    body = (
        f"Hi {owner_name},\n\n"
        f"{buyer_name} ({buyer_type}) requested {quantity} of {listing_title}.\n\n"
        f"Message: {note}\n\n"
        "Sign in to UrbanMine to accept or decline the request.\n"
    )
    return subject, body


def request_answered(buyer_name, listing_title, status, seller_name, seller_company="",
                     seller_phone=""):
    if status == "accepted":
        subject = f"Request accepted: {listing_title}"
        contact = []
        if seller_company:
            contact.append(f"Company: {seller_company}")
        if seller_phone:
            contact.append(f"Phone: {seller_phone}")
        contact_line = ("\nSeller contact:\n" + "\n".join(contact) + "\n") if contact else ""
        body = (
            f"Hi {buyer_name},\n\n"
            f"{seller_name} accepted your request for {listing_title}.\n"
            f"{contact_line}\n"
            "Sign in to UrbanMine to arrange pickup and payment.\n"
        )
    else:
        subject = f"Request declined: {listing_title}"
        body = (
            f"Hi {buyer_name},\n\n"
            f"{seller_name} declined your request for {listing_title}.\n\n"
            "The listing may still be available to request again.\n"
        )
    return subject, body


def payment_submitted(seller_name, listing_title, buyer_name, order_id, reference):
    subject = f"Payment submitted for order {order_id}"
    body = (
        f"Hi {seller_name},\n\n"
        f"{buyer_name} says they paid for {listing_title} (order {order_id}).\n\n"
        f"Reference: {reference}\n\n"
        "Check your UPI app for the credit, then approve or reject the payment "
        "in UrbanMine. The order stays on hold until you do.\n"
    )
    return subject, body


def payment_confirmed(buyer_name, listing_title, order_id):
    subject = f"Payment confirmed for {listing_title}"
    body = (
        f"Hi {buyer_name},\n\n"
        f"The seller confirmed your payment for {listing_title} (order {order_id}).\n\n"
        "Speak to the seller to arrange pickup.\n"
    )
    return subject, body


def payment_rejected(buyer_name, listing_title, order_id, reference=""):
    subject = f"Payment reference rejected for order {order_id}"
    shown = f" ({reference})" if reference else ""
    body = (
        f"Hi {buyer_name},\n\n"
        f"The seller could not match your payment reference{shown} for "
        f"{listing_title} (order {order_id}).\n\n"
        "Check the UTR in your UPI app and submit the correct reference in UrbanMine.\n"
    )
    return subject, body

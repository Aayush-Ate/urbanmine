"""Sending transactional email: SMTP when configured, a log line when not.

One function, `send_email(to, subject, body)`. It never raises: a dead mail
server must not turn a sign-up or a request into a 500. Without SMTP_HOST and
SMTP_FROM the message is only logged (never the body, which can carry a token).
"""
import logging
import os
import smtplib
from email.message import EmailMessage

log = logging.getLogger(__name__)


def smtp_configured() -> bool:
    return bool((os.getenv("SMTP_HOST") or "").strip()
                and (os.getenv("SMTP_FROM") or "").strip())


def _header(value) -> str:
    # Header injection: a newline in To/Subject would add headers.
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def send_email(to: str, subject: str, body: str) -> bool:
    host = (os.getenv("SMTP_HOST") or "").strip()
    sender = (os.getenv("SMTP_FROM") or "").strip()
    if not host or not sender or not to:
        log.info("SMTP not configured; skipped email to %s (%s)", _header(to), _header(subject))
        return False

    try:
        port = int(float(os.getenv("SMTP_PORT") or "587"))
    except ValueError:
        port = 587
    try:
        timeout = float(os.getenv("SMTP_TIMEOUT_S") or "10")
    except ValueError:
        timeout = 10.0
    user = (os.getenv("SMTP_USER") or "").strip()
    password = os.getenv("SMTP_PASSWORD") or ""
    use_ssl = (os.getenv("SMTP_SSL") or "0").strip().lower() in {"1", "true", "yes"}
    use_starttls = (os.getenv("SMTP_STARTTLS") or "1").strip().lower() not in {"0", "false", "no"}

    msg = EmailMessage()
    msg["From"] = _header(sender)
    msg["To"] = _header(to)
    msg["Subject"] = _header(subject)
    msg.set_content(body)

    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=timeout) as client:
                if user:
                    client.login(user, password)
                client.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as client:
                client.ehlo()
                if use_starttls:
                    try:
                        client.starttls()
                    except smtplib.SMTPNotSupportedError:
                        # A local relay without TLS is still a valid relay.
                        pass
                if user:
                    client.login(user, password)
                client.send_message(msg)
        return True
    except Exception:
        log.warning("could not send email to %s", _header(to), exc_info=True)
        return False

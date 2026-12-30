"""Phase 3 backoffice: profiles, sessions, email tokens, notifications, reports."""
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.core.ratelimit import SlidingWindow
from app.storage import store

TOKEN_RE = re.compile(r"Token: ([A-Za-z0-9_\-]+)")


class AccountsBase(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        self.sent = []
        self.email_patch = mock.patch.object(main, "send_email", side_effect=self._capture)
        self.email_patch.start()

    def tearDown(self):
        self.email_patch.stop()
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _capture(self, to, subject, body):
        self.sent.append({"to": to, "subject": subject, "body": body})
        return True

    def _register(self, name="Asha", email=None, password="password123"):
        email = email or f"{name.lower().replace(' ', '')}@example.com"
        r = self.client.post("/api/auth/register", json={
            "name": name, "email": email, "password": password,
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        return data["token"], data["user"]

    @staticmethod
    def _headers(token):
        return {"Authorization": f"Bearer {token}"}

    def _last_token(self):
        match = TOKEN_RE.search(self.sent[-1]["body"])
        self.assertIsNotNone(match, self.sent[-1]["body"])
        return match.group(1)

    def _set_user_fields(self, uid, **fields):
        db = store.load_db()
        for user in db["users"]:
            if user["id"] == uid:
                user.update(fields)
        store.save_db(db)


class TestProfileAndSessions(AccountsBase):
    def test_profile_update_and_public_profile_hide_email(self):
        token, user = self._register("Ravi")
        r = self.client.patch("/api/auth/me", json={
            "name": "Ravi Constructions", "phone": "+91 98765 43210",
            "company": "Ravi Demolition Co",
        }, headers=self._headers(token))
        self.assertEqual(r.status_code, 200, r.text)
        updated = r.json()["user"]
        self.assertEqual(updated["name"], "Ravi Constructions")
        self.assertEqual(updated["phone"], "+91 98765 43210")
        self.assertEqual(updated["company"], "Ravi Demolition Co")

        me = self.client.get("/api/auth/me", headers=self._headers(token)).json()["user"]
        self.assertEqual(me["company"], "Ravi Demolition Co")
        self.assertNotIn("password_hash", me)

        public = self.client.get(f"/api/users/{user['id']}").json()["user"]
        self.assertEqual(public["name"], "Ravi Constructions")
        self.assertEqual(public["phone"], "+91 98765 43210")
        self.assertNotIn("email", public)
        self.assertEqual(self.client.get("/api/users/nope").status_code, 404)

    def test_profile_validation(self):
        token, _ = self._register("Asha")
        bad_phone = self.client.patch("/api/auth/me", json={"phone": "call me"},
                                      headers=self._headers(token))
        self.assertEqual(bad_phone.status_code, 422)
        blank_name = self.client.patch("/api/auth/me", json={"name": "   "},
                                       headers=self._headers(token))
        self.assertEqual(blank_name.status_code, 422)

    def test_password_change_revokes_old_tokens(self):
        token, _ = self._register("Asha", "asha@example.com")
        wrong = self.client.post("/api/auth/change-password", json={
            "current_password": "nope", "new_password": "newpassword123",
        }, headers=self._headers(token))
        self.assertEqual(wrong.status_code, 400)

        changed = self.client.post("/api/auth/change-password", json={
            "current_password": "password123", "new_password": "newpassword123",
        }, headers=self._headers(token))
        self.assertEqual(changed.status_code, 200)
        new_token = changed.json()["token"]
        self.assertEqual(self.client.get("/api/auth/me", headers=self._headers(token)).status_code, 401)
        self.assertEqual(self.client.get("/api/auth/me", headers=self._headers(new_token)).status_code, 200)

        old_login = self.client.post("/api/auth/login", json={
            "email": "asha@example.com", "password": "password123",
        })
        self.assertEqual(old_login.status_code, 401)
        new_login = self.client.post("/api/auth/login", json={
            "email": "asha@example.com", "password": "newpassword123",
        })
        self.assertEqual(new_login.status_code, 200)

    def test_logout_all_invalidates_every_session(self):
        token, _ = self._register("Asha", "asha@example.com")
        login = self.client.post("/api/auth/login", json={
            "email": "asha@example.com", "password": "password123",
        }).json()["token"]
        self.assertEqual(self.client.post("/api/auth/logout-all",
                                          headers=self._headers(token)).status_code, 200)
        for old in (token, login):
            self.assertEqual(self.client.get("/api/auth/me", headers=self._headers(old)).status_code, 401)

    def test_delete_account_requires_password_and_removes_data(self):
        seller_token, seller = self._register("Seller", "seller@example.com")
        buyer_token, buyer = self._register("Buyer", "buyer@example.com")
        listing = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 10,
        }, headers=self._headers(seller_token)).json()
        self.client.post("/api/requests", json={"listing_id": listing["id"]},
                         headers=self._headers(buyer_token))

        wrong = self.client.request("DELETE", "/api/auth/me", json={"password": "nope"},
                                    headers=self._headers(seller_token))
        self.assertEqual(wrong.status_code, 400)
        gone = self.client.request("DELETE", "/api/auth/me", json={"password": "password123"},
                                   headers=self._headers(seller_token))
        self.assertEqual(gone.status_code, 200)
        self.assertEqual(gone.json(), {"deleted": seller["id"]})
        self.assertEqual(self.client.get("/api/auth/me",
                                         headers=self._headers(seller_token)).status_code, 401)
        self.assertEqual(self.client.get("/api/listings").json(), [])
        self.assertEqual(self.client.get("/api/requests",
                                         headers=self._headers(buyer_token)).json(), [])
        self.assertEqual(self.client.get(f"/api/users/{seller['id']}").status_code, 404)


class TestEmailFlows(AccountsBase):
    def test_register_sends_verification_and_verify_marks_account(self):
        token, user = self._register("Asha", "asha@example.com")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], "asha@example.com")
        self.assertIn("Verify", self.sent[0]["subject"])
        self.assertFalse(user["email_verified"])
        verify_token = self._last_token()

        r = self.client.post("/api/auth/verify-email", json={"token": verify_token})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["user"]["email_verified"])
        me = self.client.get("/api/auth/me", headers=self._headers(token)).json()["user"]
        self.assertTrue(me["email_verified"])
        # single-use
        self.assertEqual(
            self.client.post("/api/auth/verify-email", json={"token": verify_token}).status_code,
            400,
        )

    def test_bad_and_expired_verification_tokens_are_refused(self):
        _, user = self._register("Asha", "asha@example.com")
        bad = self.client.post("/api/auth/verify-email", json={"token": "x" * 40})
        self.assertEqual(bad.status_code, 400)
        verify_token = self._last_token()
        self._set_user_fields(user["id"], verify_expires_at="2000-01-01T00:00:00+00:00")
        expired = self.client.post("/api/auth/verify-email", json={"token": verify_token})
        self.assertEqual(expired.status_code, 400)

    def test_resend_issues_a_fresh_token(self):
        token, user = self._register("Asha", "asha@example.com")
        first = self._last_token()
        self.sent.clear()
        r = self.client.post("/api/auth/verify-email/resend", headers=self._headers(token))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self.sent), 1)
        second = self._last_token()
        self.assertNotEqual(first, second)
        self.assertEqual(
            self.client.post("/api/auth/verify-email", json={"token": second}).status_code, 200
        )
        self.sent.clear()
        self.assertEqual(
            self.client.post("/api/auth/verify-email/resend", headers=self._headers(token)).status_code,
            200,
        )
        self.assertEqual(self.sent, [])

    def test_forgot_password_is_generic_for_unknown_email(self):
        r = self.client.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True})
        self.assertEqual(self.sent, [])

    def test_reset_password_flow_revokes_sessions_and_rotates_password(self):
        token, _ = self._register("Asha", "asha@example.com")
        self.sent.clear()
        r = self.client.post("/api/auth/forgot-password", json={"email": "asha@example.com"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True})
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Reset", self.sent[0]["subject"])
        reset_token = self._last_token()

        bad = self.client.post("/api/auth/reset-password", json={
            "token": "x" * 40, "new_password": "newpassword123",
        })
        self.assertEqual(bad.status_code, 400)
        short = self.client.post("/api/auth/reset-password", json={
            "token": reset_token, "new_password": "short",
        })
        self.assertEqual(short.status_code, 422)

        ok = self.client.post("/api/auth/reset-password", json={
            "token": reset_token, "new_password": "newpassword123",
        })
        self.assertEqual(ok.status_code, 200)
        # every existing session is revoked
        self.assertEqual(self.client.get("/api/auth/me", headers=self._headers(token)).status_code, 401)
        # token is single-use
        again = self.client.post("/api/auth/reset-password", json={
            "token": reset_token, "new_password": "anotherpass456",
        })
        self.assertEqual(again.status_code, 400)
        self.assertEqual(self.client.post("/api/auth/login", json={
            "email": "asha@example.com", "password": "password123",
        }).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/login", json={
            "email": "asha@example.com", "password": "newpassword123",
        }).status_code, 200)

    def test_expired_reset_token_is_refused(self):
        _, user = self._register("Asha", "asha@example.com")
        self.sent.clear()
        self.client.post("/api/auth/forgot-password", json={"email": "asha@example.com"})
        reset_token = self._last_token()
        self._set_user_fields(user["id"], reset_expires_at=(
            datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat())
        r = self.client.post("/api/auth/reset-password", json={
            "token": reset_token, "new_password": "newpassword123",
        })
        self.assertEqual(r.status_code, 400)

    def test_email_actions_are_rate_limited(self):
        self._register("Asha", "asha@example.com")
        real_limit = self.main.EMAIL_LIMIT
        self.main.EMAIL_LIMIT = SlidingWindow(limit=1, window_s=300)
        try:
            first = self.client.post("/api/auth/forgot-password", json={"email": "asha@example.com"})
            second = self.client.post("/api/auth/forgot-password", json={"email": "asha@example.com"})
        finally:
            self.main.EMAIL_LIMIT = real_limit
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)


class TestRequestNotifications(AccountsBase):
    def setUp(self):
        super().setUp()
        self.seller_token, self.seller = self._register("Seller", "seller@example.com")
        self.buyer_token, self.buyer = self._register("Buyer", "buyer@example.com")
        self.client.patch("/api/auth/me", json={
            "phone": "+91 90000 11111", "company": "Seller Works",
        }, headers=self._headers(self.seller_token))
        self.listing = self.client.post("/api/listings", json={
            "material": "Bricks", "quantity": 100, "title": "Bricks — 100",
        }, headers=self._headers(self.seller_token)).json()
        self.sent.clear()

    def test_new_request_notifies_the_owner(self):
        r = self.client.post("/api/requests", json={
            "listing_id": self.listing["id"], "quantity": 20, "message": "Can pick up Friday",
        }, headers=self._headers(self.buyer_token))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], "seller@example.com")
        self.assertIn("New request", self.sent[0]["subject"])
        self.assertIn("Buyer", self.sent[0]["body"])
        self.assertIn("Can pick up Friday", self.sent[0]["body"])
        self.assertIn("20", self.sent[0]["body"])

    def test_acceptance_notifies_the_buyer_with_seller_contact_once(self):
        req = self.client.post("/api/requests", json={
            "listing_id": self.listing["id"], "quantity": 20,
        }, headers=self._headers(self.buyer_token)).json()
        self.sent.clear()
        accepted = self.client.patch(f"/api/requests/{req['id']}", json={"status": "accepted"},
                                     headers=self._headers(self.seller_token))
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(len(self.sent), 1)
        mail = self.sent[0]
        self.assertEqual(mail["to"], "buyer@example.com")
        self.assertIn("accepted", mail["subject"])
        self.assertIn("+91 90000 11111", mail["body"])
        self.assertIn("Seller Works", mail["body"])
        # re-sending the same status is a no-op and must not email again
        again = self.client.patch(f"/api/requests/{req['id']}", json={"status": "accepted"},
                                  headers=self._headers(self.seller_token))
        self.assertEqual(again.status_code, 200)
        self.assertEqual(len(self.sent), 1)

    def test_decline_notifies_the_buyer(self):
        req = self.client.post("/api/requests", json={
            "listing_id": self.listing["id"], "quantity": 20,
        }, headers=self._headers(self.buyer_token)).json()
        self.sent.clear()
        declined = self.client.patch(f"/api/requests/{req['id']}", json={"status": "declined"},
                                     headers=self._headers(self.seller_token))
        self.assertEqual(declined.status_code, 200)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], "buyer@example.com")
        self.assertIn("declined", self.sent[0]["subject"])


class TestReportsAndModeration(AccountsBase):
    def setUp(self):
        super().setUp()
        self.seller_token, self.seller = self._register("Seller", "seller@example.com")
        self.buyer_token, self.buyer = self._register("Buyer", "buyer@example.com")
        self.admin_token, self.admin = self._register("Admin", "admin@example.com")
        self.listing = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 10,
        }, headers=self._headers(self.seller_token)).json()
        self.sent.clear()

    def test_report_validation_and_duplicate_guard(self):
        self.assertEqual(self.client.post(
            f"/api/listings/{self.listing['id']}/reports", json={"reason": "spam"},
        ).status_code, 401)
        self.assertEqual(self.client.post(
            "/api/listings/nope/reports", json={"reason": "spam"},
            headers=self._headers(self.buyer_token),
        ).status_code, 404)
        self.assertEqual(self.client.post(
            f"/api/listings/{self.listing['id']}/reports", json={"reason": "spam"},
            headers=self._headers(self.seller_token),
        ).status_code, 400)
        self.assertEqual(self.client.post(
            f"/api/listings/{self.listing['id']}/reports", json={"reason": "nonsense"},
            headers=self._headers(self.buyer_token),
        ).status_code, 422)

        created = self.client.post(
            f"/api/listings/{self.listing['id']}/reports",
            json={"reason": "misleading", "message": "Photo is not this pile"},
            headers=self._headers(self.buyer_token),
        )
        self.assertEqual(created.status_code, 200)
        report = created.json()
        self.assertEqual(report["status"], "open")
        self.assertEqual(report["reporter_id"], self.buyer["id"])
        dup = self.client.post(
            f"/api/listings/{self.listing['id']}/reports", json={"reason": "spam"},
            headers=self._headers(self.buyer_token),
        )
        self.assertEqual(dup.status_code, 409)

    def test_admin_can_resolve_report_and_hide_listing(self):
        report = self.client.post(
            f"/api/listings/{self.listing['id']}/reports", json={"reason": "unsafe"},
            headers=self._headers(self.buyer_token),
        ).json()

        nav = self.client.get("/api/admin/reports", headers=self._headers(self.buyer_token))
        self.assertEqual(nav.status_code, 403)

        with mock.patch.dict(os.environ, {"ADMIN_EMAILS": "admin@example.com"}):
            listing_reports = self.client.get("/api/admin/reports?status=open",
                                              headers=self._headers(self.admin_token))
            self.assertEqual(listing_reports.status_code, 200)
            self.assertEqual([r["id"] for r in listing_reports.json()], [report["id"]])

            resolved = self.client.patch(
                f"/api/admin/reports/{report['id']}",
                json={"status": "resolved", "hide_listing": True},
                headers=self._headers(self.admin_token),
            )
            self.assertEqual(resolved.status_code, 200)
            body = resolved.json()
            self.assertEqual(body["status"], "resolved")
            self.assertEqual(body["action"], "listing_hidden")
            self.assertEqual(body["resolved_by"], self.admin["id"])

        hidden = self.client.get(f"/api/listings/{self.listing['id']}").json()
        self.assertEqual(hidden["status"], "draft")
        self.assertEqual(self.client.get("/api/listings").json(), [])


class TestMailer(unittest.TestCase):
    def test_unconfigured_mailer_returns_false(self):
        from app.core import mailer
        with mock.patch.dict(os.environ, {"SMTP_HOST": "", "SMTP_FROM": ""}):
            self.assertFalse(mailer.smtp_configured())
            self.assertFalse(mailer.send_email("a@example.com", "Hi", "Body"))

    def test_configured_mailer_sends_through_smtp(self):
        from app.core import mailer
        instances = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                self.host, self.port, self.timeout = host, port, timeout
                self.tls = False
                self.sent = []
                instances.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def ehlo(self):
                pass

            def starttls(self):
                self.tls = True

            def send_message(self, msg):
                self.sent.append(msg)

        env = {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587",
               "SMTP_FROM": "UrbanMine <no-reply@example.com>", "SMTP_STARTTLS": "1"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(mailer.smtplib, "SMTP", FakeSMTP):
            ok = mailer.send_email("a@example.com", "Hi\nthere", "Body line")
        self.assertTrue(ok)
        self.assertEqual(len(instances), 1)
        self.assertTrue(instances[0].tls)
        message = instances[0].sent[0]
        self.assertEqual(message["To"], "a@example.com")
        self.assertEqual(message["Subject"], "Hi there")
        self.assertIn("Body line", message.get_content())

    def test_mailer_failure_is_swallowed(self):
        from app.core import mailer

        class BrokenSMTP:
            def __init__(self, *args, **kwargs):
                raise OSError("smtp down")

        env = {"SMTP_HOST": "smtp.example.com", "SMTP_FROM": "no-reply@example.com"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(mailer.smtplib, "SMTP", BrokenSMTP):
            self.assertFalse(mailer.send_email("a@example.com", "Hi", "Body"))


if __name__ == "__main__":
    unittest.main()

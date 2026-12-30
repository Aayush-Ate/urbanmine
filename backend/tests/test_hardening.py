"""The three bypasses the local test found, pinned so they stay closed.

1. A token signed with the old hardcoded fallback key opened any account.
2. Login had no limit, so passwords could be tried in a loop.
3. The rate limiter trusted an address header the caller controls.

Every case runs against the in-process app with a temp data file. No network.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jwt
from fastapi.testclient import TestClient

from app import auth
from app.storage import store

OLD_FALLBACK = "urbanmine-dev-secret-change-in-production-32plus-bytes"


class TestForgedToken(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        r = self.client.post("/api/auth/register", json={
            "name": "Victim", "email": "victim@example.com", "password": "password123",
        })
        self.user = r.json()["user"]

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _forged(self, key):
        token = jwt.encode({"sub": self.user["id"], "email": self.user["email"]}, key,
                           algorithm="HS256")
        return self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})

    def test_old_constant_key_no_longer_works_without_jwt_secret(self):
        # No JWT_SECRET: the key must be random, so the published constant is dead.
        with mock.patch.dict(os.environ, {"JWT_SECRET": ""}), \
                mock.patch.object(auth, "_RUNTIME_SECRET", None):
            self.assertEqual(self._forged(OLD_FALLBACK).status_code, 401)

    def test_a_configured_secret_is_the_only_one_that_signs(self):
        with mock.patch.dict(os.environ, {"JWT_SECRET": "real-secret-for-this-test-32bytes!!"}):
            self.assertEqual(self._forged(OLD_FALLBACK).status_code, 401)

    def test_the_configured_secret_still_works(self):
        with mock.patch.dict(os.environ, {"JWT_SECRET": "real-secret-for-this-test-32bytes!!"}):
            token = jwt.encode({"sub": self.user["id"]}, "real-secret-for-this-test-32bytes!!",
                               algorithm="HS256")
            r = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["id"], self.user["id"])


class TestLoginThrottle(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        self.real_limit = main.LOGIN_LIMIT
        main.LOGIN_LIMIT = main.SlidingWindow(limit=3, window_s=300)
        self.client.post("/api/auth/register", json={
            "name": "Target", "email": "target@example.com", "password": "password123",
        })

    def tearDown(self):
        self.main.LOGIN_LIMIT = self.real_limit
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _try(self, password):
        return self.client.post("/api/auth/login", json={
            "email": "target@example.com", "password": password,
        })

    def test_guessing_stops_after_the_limit(self):
        for i in range(3):
            self.assertEqual(self._try(f"guess{i}").status_code, 401)
        self.assertEqual(self._try("guess3").status_code, 429)
        # The real password is refused too while the window is open: the block is
        # on the account and address, not on wrong guesses only.
        self.assertEqual(self._try("password123").status_code, 429)

    def test_another_account_is_not_affected(self):
        for i in range(3):
            self._try(f"guess{i}")
        self.client.post("/api/auth/register", json={
            "name": "Other", "email": "other@example.com", "password": "password123",
        })
        r = self.client.post("/api/auth/login", json={
            "email": "other@example.com", "password": "password123",
        })
        self.assertEqual(r.status_code, 200)


class TestRegisterThrottle(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        self.real_limit = main.REGISTER_LIMIT
        main.REGISTER_LIMIT = main.SlidingWindow(limit=2, window_s=300)

    def tearDown(self):
        self.main.REGISTER_LIMIT = self.real_limit
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _register(self, n):
        return self.client.post("/api/auth/register", json={
            "name": f"User {n}", "email": f"user{n}@example.com", "password": "password123",
        })

    def test_account_creation_stops_after_the_limit(self):
        self.assertEqual(self._register(1).status_code, 200)
        self.assertEqual(self._register(2).status_code, 200)
        self.assertEqual(self._register(3).status_code, 429)


class TestLoginTiming(unittest.TestCase):
    def test_unknown_email_still_runs_the_password_hash(self):
        # returning early made "no such account" measurably faster than
        # "wrong password", which tells an attacker which emails exist
        from app import main
        client = TestClient(main.app)
        with mock.patch("app.auth.verify_password", return_value=False) as verify:
            r = client.post("/api/auth/login", json={
                "email": "nobody@example.com", "password": "whatever",
            })
        self.assertEqual(r.status_code, 401)
        verify.assert_called_once()


class TestContainerIgnoresForwardedHeaders(unittest.TestCase):
    def test_uvicorn_does_not_trust_proxy_headers(self):
        # uvicorn rewrites request.client.host from X-Forwarded-For when the peer
        # is localhost, so a direct caller could rotate that header and get a
        # fresh rate-limit bucket per request. The container opts out; only
        # client_ip() reads the headers, and only with TRUST_PROXY_HEADERS on.
        for name in ("Dockerfile", "Dockerfile.full"):
            text = (Path(__file__).resolve().parents[1] / name).read_text()
            self.assertIn("--no-proxy-headers", text, f"{name} must not trust proxy headers")


class TestConcurrentWrites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def test_two_registrations_at_once_both_survive(self):
        # Routes read, change and save as separate steps in worker threads. A
        # slow save makes the interleave real: without db_lock both loaded the
        # same snapshot and the second save erased the first account.
        import time
        from concurrent.futures import ThreadPoolExecutor
        from app import main
        real_save = main.save_db

        def slow_save(db):
            time.sleep(0.05)
            real_save(db)

        def register(email):
            client = TestClient(main.app)
            return client.post("/api/auth/register", json={
                "name": "User", "email": email, "password": "password123",
            }).status_code

        with mock.patch.object(main, "save_db", side_effect=slow_save):
            with ThreadPoolExecutor(max_workers=2) as pool:
                codes = list(pool.map(register, ["one@example.com", "two@example.com"]))
        self.assertEqual(codes, [200, 200])
        emails = {u["email"] for u in store.load_db()["users"]}
        self.assertEqual(emails, {"one@example.com", "two@example.com"})


if __name__ == "__main__":
    unittest.main()

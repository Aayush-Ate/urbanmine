"""Tests for email/password auth, JWT verification, and ownership enforcement."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.storage import store


class TestAuthAndOwnership(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _register(self, name, email, password="password123"):
        r = self.client.post("/api/auth/register", json={
            "name": name, "email": email, "password": password,
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertIn("token", data)
        self.assertNotIn("password_hash", data["user"])
        return data["token"], data["user"]

    def _headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    def test_register_login_and_me(self):
        token, user = self._register("Ravi", "Ravi@Example.com")
        self.assertEqual(user["email"], "ravi@example.com")

        # Duplicate email (case-insensitive) is rejected.
        dup = self.client.post("/api/auth/register", json={
            "name": "Other", "email": "ravi@example.com", "password": "password123",
        })
        self.assertEqual(dup.status_code, 409)

        # Wrong password fails.
        bad = self.client.post("/api/auth/login", json={
            "email": "ravi@example.com", "password": "wrong",
        })
        self.assertEqual(bad.status_code, 401)

        # Valid login works.
        ok = self.client.post("/api/auth/login", json={
            "email": "RAVI@example.com", "password": "password123",
        })
        self.assertEqual(ok.status_code, 200)
        login_token = ok.json()["token"]

        me = self.client.get("/api/auth/me", headers=self._headers(login_token))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["user"]["id"], user["id"])

        # Missing or invalid token returns 401.
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(
            self.client.get("/api/auth/me", headers=self._headers("bad.jwt.token")).status_code,
            401,
        )

    def test_unauthenticated_writes_return_401(self):
        self.assertEqual(
            self.client.post("/api/listings", json={"material": "Wood", "quantity": 10}).status_code,
            401,
        )
        self.assertEqual(
            self.client.patch("/api/listings/abc", json={"quantity": 5}).status_code,
            401,
        )
        self.assertEqual(self.client.delete("/api/listings/abc").status_code, 401)
        self.assertEqual(
            self.client.post("/api/requests", json={"listing_id": "abc"}).status_code,
            401,
        )
        self.assertEqual(self.client.get("/api/requests").status_code, 401)
        self.assertEqual(
            self.client.patch("/api/requests/abc", json={"status": "accepted"}).status_code,
            401,
        )

    def test_public_read_routes_stay_open(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/listings").status_code, 200)
        self.assertEqual(
            self.client.post("/api/match", json={
                "material": "Wood", "quantity": 10, "lat": 12.97, "lng": 77.59,
            }).status_code,
            200,
        )

    def test_ownership_enforcement_across_users(self):
        seller_tok, seller = self._register("Seller One", "seller@example.com")
        buyer_tok, buyer = self._register("Buyer Two", "buyer@example.com")
        third_tok, _ = self._register("Third User", "third@example.com")

        # Seller creates listing; owner_id and default contractor are attached.
        created = self.client.post(
            "/api/listings",
            json={"material": "Bricks", "quantity": 200},
            headers=self._headers(seller_tok),
        )
        self.assertEqual(created.status_code, 200)
        listing = created.json()
        self.assertEqual(listing["owner_id"], seller["id"])
        self.assertEqual(listing["contractor"], "Seller One")

        # Second user cannot edit or delete seller's listing.
        self.assertEqual(
            self.client.patch(
                f"/api/listings/{listing['id']}",
                json={"quantity": 50},
                headers=self._headers(buyer_tok),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/listings/{listing['id']}",
                headers=self._headers(buyer_tok),
            ).status_code,
            403,
        )

        # Seller cannot request their own listing.
        self_req = self.client.post(
            "/api/requests",
            json={"listing_id": listing["id"]},
            headers=self._headers(seller_tok),
        )
        self.assertEqual(self_req.status_code, 400)

        # Buyer requests the listing; buyer_id and default buyer_name are attached.
        req_resp = self.client.post(
            "/api/requests",
            json={"listing_id": listing["id"], "message": "Can pick up tomorrow"},
            headers=self._headers(buyer_tok),
        )
        self.assertEqual(req_resp.status_code, 200)
        req = req_resp.json()
        self.assertEqual(req["buyer_id"], buyer["id"])
        self.assertEqual(req["buyer_name"], "Buyer Two")

        # Buyer and unrelated third user cannot accept/decline the request.
        self.assertEqual(
            self.client.patch(
                f"/api/requests/{req['id']}",
                json={"status": "accepted"},
                headers=self._headers(buyer_tok),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/requests/{req['id']}",
                json={"status": "accepted"},
                headers=self._headers(third_tok),
            ).status_code,
            403,
        )

        # GET /api/requests returns direction="incoming" for seller, "outgoing" for buyer, [] for third.
        seller_reqs = self.client.get("/api/requests", headers=self._headers(seller_tok)).json()
        self.assertEqual(len(seller_reqs), 1)
        self.assertEqual(seller_reqs[0]["direction"], "incoming")

        buyer_reqs = self.client.get("/api/requests", headers=self._headers(buyer_tok)).json()
        self.assertEqual(len(buyer_reqs), 1)
        self.assertEqual(buyer_reqs[0]["direction"], "outgoing")

        third_reqs = self.client.get("/api/requests", headers=self._headers(third_tok)).json()
        self.assertEqual(third_reqs, [])

        # Seller accepts the request.
        accepted = self.client.patch(
            f"/api/requests/{req['id']}",
            json={"status": "accepted"},
            headers=self._headers(seller_tok),
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["status"], "accepted")


if __name__ == "__main__":
    unittest.main()

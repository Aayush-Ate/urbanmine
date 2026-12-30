"""Tests for buyer request acceptance updating listing inventory and status."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.storage import store


class TestRequestAcceptInventory(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        seller = self.client.post("/api/auth/register", json={
            "name": "Seller", "email": "seller@example.com", "password": "password123",
        })
        buyer = self.client.post("/api/auth/register", json={
            "name": "Asha", "email": "asha@example.com", "password": "password123",
        })
        buyer2 = self.client.post("/api/auth/register", json={
            "name": "Vikram", "email": "vikram@example.com", "password": "password123",
        })
        self.seller_headers = {"Authorization": f"Bearer {seller.json()['token']}"}
        self.buyer_headers = {"Authorization": f"Bearer {buyer.json()['token']}"}
        self.buyer2_headers = {"Authorization": f"Bearer {buyer2.json()['token']}"}

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _create_listing(self, quantity=100):
        r = self.client.post("/api/listings", json={
            "material": "Bricks", "quantity": quantity, "condition": "Good",
        }, headers=self.seller_headers)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def _create_request(self, listing_id, quantity=None, headers=None):
        body = {"listing_id": listing_id, "buyer_name": "Asha"}
        if quantity is not None:
            body["quantity"] = quantity
        r = self.client.post("/api/requests", json=body, headers=headers or self.buyer_headers)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_accepting_full_request_marks_listing_sold(self):
        listing = self._create_listing(quantity=100)
        req = self._create_request(listing["id"])
        r = self.client.patch(
            f"/api/requests/{req['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "accepted")

        updated = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(updated["status"], "sold")
        self.assertEqual(self.client.get("/api/listings").json(), [])

    def test_accepting_partial_requests_decrements_until_sold(self):
        listing = self._create_listing(quantity=100)
        req1 = self._create_request(listing["id"], quantity=40)
        req2 = self._create_request(listing["id"], quantity=60, headers=self.buyer2_headers)

        r1 = self.client.patch(
            f"/api/requests/{req1['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        self.assertEqual(r1.status_code, 200)
        mid = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(mid["quantity"], 60)
        self.assertEqual(mid["status"], "active")

        # Re-accepting the same request must not decrement twice.
        r1_again = self.client.patch(
            f"/api/requests/{req1['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        self.assertEqual(r1_again.status_code, 200)
        still_mid = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(still_mid["quantity"], 60)

        r2 = self.client.patch(
            f"/api/requests/{req2['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        self.assertEqual(r2.status_code, 200)
        sold = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(sold["status"], "sold")

    def test_declining_request_leaves_listing_active(self):
        listing = self._create_listing(quantity=50)
        req = self._create_request(listing["id"], quantity=50)
        r = self.client.patch(
            f"/api/requests/{req['id']}", json={"status": "declined"}, headers=self.seller_headers,
        )
        self.assertEqual(r.status_code, 200)
        kept = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(kept["status"], "active")
        self.assertEqual(kept["quantity"], 50)

    def test_an_answered_request_cannot_be_flipped_back(self):
        # accepted → declined → accepted used to deduct the same quantity twice.
        listing = self._create_listing(quantity=100)
        req = self._create_request(listing["id"], quantity=40)
        self.client.patch(
            f"/api/requests/{req['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        flipped = self.client.patch(
            f"/api/requests/{req['id']}", json={"status": "declined"}, headers=self.seller_headers,
        )
        self.assertEqual(flipped.status_code, 409)
        again = self.client.patch(
            f"/api/requests/{req['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(self.client.get(f"/api/listings/{listing['id']}").json()["quantity"], 60)

    def test_request_on_a_sold_listing_is_refused(self):
        listing = self._create_listing(quantity=10)
        req = self._create_request(listing["id"], quantity=10)
        self.client.patch(
            f"/api/requests/{req['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        r = self.client.post(
            "/api/requests", json={"listing_id": listing["id"]}, headers=self.buyer_headers,
        )
        self.assertEqual(r.status_code, 400)

    def test_a_pending_request_cannot_be_accepted_after_the_listing_sold(self):
        listing = self._create_listing(quantity=100)
        first = self._create_request(listing["id"], quantity=100)
        second = self._create_request(listing["id"], quantity=50, headers=self.buyer2_headers)
        self.client.patch(
            f"/api/requests/{first['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        r = self.client.patch(
            f"/api/requests/{second['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.client.get(f"/api/listings/{listing['id']}").json()["status"], "sold")

    def test_duplicate_pending_request_is_refused(self):
        listing = self._create_listing(quantity=100)
        self._create_request(listing["id"], quantity=40)
        r = self.client.post("/api/requests", json={
            "listing_id": listing["id"], "quantity": 40,
        }, headers=self.buyer_headers)
        self.assertEqual(r.status_code, 409)

    def test_request_more_than_available_is_refused(self):
        listing = self._create_listing(quantity=50)
        r = self.client.post("/api/requests", json={
            "listing_id": listing["id"], "quantity": 51,
        }, headers=self.buyer_headers)
        self.assertEqual(r.status_code, 400)

    def test_second_acceptance_cannot_oversell_remaining_stock(self):
        listing = self._create_listing(quantity=100)
        req1 = self._create_request(listing["id"], quantity=60)
        req2 = self._create_request(listing["id"], quantity=60, headers=self.buyer2_headers)
        self.assertEqual(self.client.patch(
            f"/api/requests/{req1['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        ).status_code, 200)
        # 40 left, second buyer asked for 60: refuse instead of marking it sold
        r = self.client.patch(
            f"/api/requests/{req2['id']}", json={"status": "accepted"}, headers=self.seller_headers,
        )
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"], "Only 40 left in this listing")
        updated = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(updated["status"], "active")
        self.assertEqual(updated["quantity"], 40)

    def test_buyer_can_cancel_a_pending_request(self):
        listing = self._create_listing(quantity=100)
        req = self._create_request(listing["id"], quantity=40)
        self.assertEqual(self.client.delete(
            f"/api/requests/{req['id']}", headers=self.buyer2_headers,
        ).status_code, 403)
        r = self.client.delete(f"/api/requests/{req['id']}", headers=self.buyer_headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"deleted": req["id"]})
        self.assertEqual(self.client.get("/api/requests", headers=self.buyer_headers).json(), [])
        self.assertEqual(self.client.get("/api/requests", headers=self.seller_headers).json(), [])
        self.assertEqual(self.client.delete(
            f"/api/requests/{req['id']}", headers=self.buyer_headers,
        ).status_code, 404)

    def test_cannot_cancel_an_answered_request(self):
        listing = self._create_listing(quantity=100)
        req = self._create_request(listing["id"], quantity=40)
        self.client.patch(f"/api/requests/{req['id']}", json={"status": "declined"},
                          headers=self.seller_headers)
        r = self.client.delete(f"/api/requests/{req['id']}", headers=self.buyer_headers)
        self.assertEqual(r.status_code, 409)


if __name__ == "__main__":
    unittest.main()

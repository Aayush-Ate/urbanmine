"""Phase 1 marketplace rules through the API: expiry, duplicates, search, match.

Each case uses a throwaway data.json and a fresh in-process app.
"""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.listings import expire_listings, is_expired
from app.storage import store


class TestMarketplaceRules(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        seller = self.client.post("/api/auth/register", json={
            "name": "Seller", "email": "seller@example.com", "password": "password123",
        })
        self.headers = {"Authorization": f"Bearer {seller.json()['token']}"}

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _create(self, **body):
        payload = {"material": "Wood", "quantity": 10, "condition": "Good"}
        payload.update(body)
        r = self.client.post("/api/listings", json=payload, headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _set_expiry(self, listing_id, value):
        db = store.load_db()
        for listing in db["listings"]:
            if listing["id"] == listing_id:
                listing["expires_at"] = value
        store.save_db(db)

    def test_search_matches_material_synonyms(self):
        self._create(material="Wood", title="Wood — 10")
        self._create(material="Bricks", title="Bricks — 10", quantity=20)
        self._create(material="Metal", title="Metal — 10", quantity=30)

        timber = self.client.get("/api/listings?q=timber").json()
        self.assertEqual([l["material"] for l in timber], ["Wood"])
        steel = self.client.get("/api/listings?q=steel").json()
        self.assertEqual([l["material"] for l in steel], ["Metal"])
        brick = self.client.get("/api/listings?q=brick").json()
        self.assertEqual([l["material"] for l in brick], ["Bricks"])

    def test_match_only_returns_the_requested_material(self):
        self._create(material="Bricks", quantity=500, lat=12.97, lng=77.59)
        self._create(material="Wood", quantity=500, lat=12.971, lng=77.591)
        r = self.client.post("/api/match", json={
            "material": "Bricks", "quantity": 100, "lat": 12.97, "lng": 77.59,
        })
        self.assertEqual(r.status_code, 200)
        results = r.json()["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["material"], "Bricks")

    def test_expired_listing_is_hidden_and_marked_expired(self):
        listing = self._create(lat=12.97, lng=77.59)
        self._set_expiry(listing["id"], "2000-01-01T00:00:00+00:00")

        self.assertEqual(self.client.get("/api/listings").json(), [])
        self.assertEqual(
            self.client.get(f"/api/listings/{listing['id']}").json()["status"], "expired"
        )
        match = self.client.post("/api/match", json={
            "material": "Wood", "quantity": 10, "lat": 12.97, "lng": 77.59,
        }).json()
        self.assertEqual(match["results"], [])

    def test_owner_can_renew_an_expired_listing(self):
        listing = self._create()
        self._set_expiry(listing["id"], "2000-01-01T00:00:00+00:00")
        self.client.get("/api/listings")  # sweep marks it expired
        r = self.client.patch(
            f"/api/listings/{listing['id']}", json={"status": "active"}, headers=self.headers,
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "active")
        self.assertGreater(r.json()["expires_at"], datetime.now(timezone.utc).isoformat())
        self.assertEqual(len(self.client.get("/api/listings").json()), 1)

    def test_duplicate_listing_is_not_stored_twice(self):
        body = {"material": "Bricks", "quantity": 10, "title": "Bricks — 10",
                "image_url": "/uploads/abc.jpg"}
        first = self._create(**body)
        second = self._create(**body)
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(self.client.get("/api/listings").json()), 1)

    def test_same_photo_with_a_different_quantity_is_allowed(self):
        first = self._create(image_url="/uploads/abc.jpg", title="Bricks — 10", material="Bricks")
        second = self._create(image_url="/uploads/abc.jpg", title="Bricks — 20", material="Bricks",
                              quantity=20)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(self.client.get("/api/listings").json()), 2)

    def test_legacy_listing_without_expires_at_ages_from_created_at(self):
        now = datetime.now(timezone.utc)
        old = {"status": "active", "created_at": (now - timedelta(days=31)).isoformat()}
        fresh = {"status": "active", "created_at": (now - timedelta(days=1)).isoformat()}
        self.assertTrue(is_expired(old, now, 30))
        self.assertFalse(is_expired(fresh, now, 30))
        db = {"listings": [old, fresh]}
        self.assertTrue(expire_listings(db, now, 30))
        self.assertEqual(old["status"], "expired")
        self.assertEqual(fresh["status"], "active")
        self.assertIn("expires_at", fresh)


if __name__ == "__main__":
    unittest.main()

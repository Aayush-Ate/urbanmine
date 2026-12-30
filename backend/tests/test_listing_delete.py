"""DELETE /api/listings/{id} removes the listing and leaves no dead photo.

Temp DATA_FILE, fake photo URLs, so the real database and uploads folder are
never touched.
"""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.storage import store


class TestListingDelete(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        r = self.client.post("/api/auth/register", json={
            "name": "Owner", "email": "owner@example.com", "password": "password123",
        })
        self.headers = {"Authorization": f"Bearer {r.json()['token']}"}

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _create(self, **extra):
        body = {"material": "Wood", "quantity": 10, "condition": "Good", "title": "Delete me"}
        body.update(extra)
        r = self.client.post("/api/listings", json=body, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_delete_removes_it_from_the_marketplace(self):
        listing = self._create()
        r = self.client.delete(f"/api/listings/{listing['id']}", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"deleted": listing["id"]})
        self.assertEqual(self.client.get("/api/listings").json(), [])

    def test_unknown_listing_is_a_404(self):
        r = self.client.delete("/api/listings/nope", headers=self.headers)
        self.assertEqual(r.status_code, 404)

    def test_shared_photo_survives_until_the_last_listing_goes(self):
        # both listings point at the same photo, so deleting one must not
        # leave the other pointing at a deleted file
        first = self._create(image_url="/uploads/keep.jpg", thumb_url="/uploads/tkeep.jpg")
        self._create(quantity=20, image_url="/uploads/keep.jpg", thumb_url="/uploads/tkeep.jpg")
        self.assertEqual(
            self.client.delete(f"/api/listings/{first['id']}", headers=self.headers).status_code,
            200,
        )
        left = self.client.get("/api/listings").json()
        self.assertEqual(len(left), 1)
        self.assertEqual(left[0]["image_url"], "/uploads/keep.jpg")

    def test_deleting_a_listing_drops_its_requests(self):
        listing = self._create()
        buyer = self.client.post("/api/auth/register", json={
            "name": "Buyer", "email": "buyer@example.com", "password": "password123",
        }).json()
        bheaders = {"Authorization": f"Bearer {buyer['token']}"}
        self.client.post("/api/requests", json={"listing_id": listing["id"]}, headers=bheaders)
        self.assertEqual(
            self.client.delete(f"/api/listings/{listing['id']}", headers=self.headers).status_code,
            200,
        )
        # no dead handshake left on the buyer's sent list
        self.assertEqual(self.client.get("/api/requests", headers=bheaders).json(), [])

    def test_accepted_request_history_survives_listing_delete(self):
        listing = self._create()
        buyer = self.client.post("/api/auth/register", json={
            "name": "Buyer", "email": "buyer@example.com", "password": "password123",
        }).json()
        bheaders = {"Authorization": f"Bearer {buyer['token']}"}
        req = self.client.post(
            "/api/requests", json={"listing_id": listing["id"]}, headers=bheaders,
        ).json()
        self.assertEqual(self.client.patch(
            f"/api/requests/{req['id']}", json={"status": "accepted"}, headers=self.headers,
        ).status_code, 200)
        self.assertEqual(self.client.delete(
            f"/api/listings/{listing['id']}", headers=self.headers,
        ).status_code, 200)

        # the transaction stays visible to both sides after the listing is gone
        buyer_seen = self.client.get("/api/requests", headers=bheaders).json()
        self.assertEqual(len(buyer_seen), 1)
        self.assertEqual(buyer_seen[0]["status"], "accepted")
        self.assertEqual(buyer_seen[0]["direction"], "outgoing")
        seller_seen = self.client.get("/api/requests", headers=self.headers).json()
        self.assertEqual(len(seller_seen), 1)
        self.assertEqual(seller_seen[0]["status"], "accepted")
        self.assertEqual(seller_seen[0]["direction"], "incoming")

    def test_a_similarly_named_photo_does_not_keep_the_deleted_photo(self):
        # a substring check treated /uploads/xabc.jpg as a use of /uploads/abc.jpg
        # and leaked the deleted file forever
        real_dir = store.UPLOAD_DIR
        with tempfile.TemporaryDirectory() as tmp:
            store.UPLOAD_DIR = Path(tmp)
            try:
                (Path(tmp) / "abc.jpg").write_bytes(b"1")
                (Path(tmp) / "xabc.jpg").write_bytes(b"2")
                first = self._create(image_url="/uploads/abc.jpg")
                self._create(image_url="/uploads/xabc.jpg")
                r = self.client.delete(f"/api/listings/{first['id']}", headers=self.headers)
                self.assertEqual(r.status_code, 200)
                self.assertFalse((Path(tmp) / "abc.jpg").exists())
                self.assertTrue((Path(tmp) / "xabc.jpg").exists())
            finally:
                store.UPLOAD_DIR = real_dir


if __name__ == "__main__":
    unittest.main()

"""The rules the security pass added, pinned so they cannot quietly regress.

These are the cheap checks: what the API accepts, what it refuses, and what a
caller is allowed to make it do with a path. Auth and a shared rate limit are
not here because they are not built — docs/SECURITY.md says so plainly.
"""
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from app.core.ratelimit import SlidingWindow
from app.storage import store


def photo():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(10, 120, 60)).save(buf, format="JPEG")
    return buf.getvalue()


class TestListingValidation(unittest.TestCase):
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
            "name": "Buyer", "email": "buyer@example.com", "password": "password123",
        })
        self.headers = {"Authorization": f"Bearer {seller.json()['token']}"}
        self.buyer_headers = {"Authorization": f"Bearer {buyer.json()['token']}"}

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def test_photo_url_outside_uploads_is_dropped(self):
        # DELETE takes the last path segment of this string and unlinks it
        r = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 10,
            "image_url": "/uploads/../../../etc/passwd",
            "thumb_url": "https://example.com/tracker.gif",
        }, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["image_url"])
        self.assertIsNone(r.json()["thumb_url"])

    def test_our_own_upload_url_is_kept(self):
        r = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 10, "image_url": "/uploads/a1b2c3d4e5.jpg",
        }, headers=self.headers)
        self.assertEqual(r.json()["image_url"], "/uploads/a1b2c3d4e5.jpg")

    def test_negative_quantity_is_refused(self):
        r = self.client.post("/api/listings", json={"material": "Wood", "quantity": -5}, headers=self.headers)
        self.assertEqual(r.status_code, 422)

    def test_unknown_condition_is_refused(self):
        r = self.client.post("/api/listings",
                             json={"material": "Wood", "quantity": 5,
                                   "condition": "Mint"},
                             headers=self.headers)
        self.assertEqual(r.status_code, 422)

    def test_unknown_material_is_refused(self):
        # the catalog has no unit or price for this, so it used to be stored
        # with the pcs / ₹100 fallback
        r = self.client.post("/api/listings",
                             json={"material": "Uranium", "quantity": 5},
                             headers=self.headers)
        self.assertEqual(r.status_code, 422)

    def test_material_name_is_canonicalised(self):
        r = self.client.post("/api/listings",
                             json={"material": "bricks", "quantity": 5},
                             headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["material"], "Bricks")

    def test_out_of_range_coordinates_are_refused(self):
        r = self.client.post("/api/listings",
                             json={"material": "Wood", "quantity": 5,
                                   "lat": 500, "lng": 77.6},
                             headers=self.headers)
        self.assertEqual(r.status_code, 422)

    def test_box_outside_the_frame_becomes_no_box(self):
        r = self.client.post("/api/listings",
                             json={"material": "Wood", "quantity": 5,
                                   "bbox": [0.5, 0.5, 0.2, 0.9]},
                             headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["bbox"])

    def test_unknown_request_status_is_refused(self):
        listing = self.client.post("/api/listings",
                                   json={"material": "Wood", "quantity": 5},
                                   headers=self.headers).json()
        req = self.client.post("/api/requests", json={
            "listing_id": listing["id"], "buyer_name": "A",
        }, headers=self.buyer_headers).json()
        r = self.client.patch(f"/api/requests/{req['id']}", json={"status": "deleted"}, headers=self.headers)
        self.assertEqual(r.status_code, 422)

    def test_blank_title_and_unit_fall_back_to_defaults(self):
        r = self.client.post("/api/listings",
                             json={"material": "Wood", "quantity": 5,
                                   "title": "   ", "unit": "  "},
                             headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["title"].startswith("Wood"))
        self.assertEqual(r.json()["unit"], "sq ft")

    def test_dimensions_keep_only_sane_measurements(self):
        # a junk key or NaN would render as "NaN ft" on the listing card
        r = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 10,
            "dimensions": {"length_mm": 2400, "width_mm": "nan", "height_mm": -5,
                           "junk": 3, "kg": 12.5},
        }, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["dimensions"], {"length_mm": 2400.0, "kg": 12.5})

    def test_owner_can_edit_listing_text_and_price(self):
        created = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 5, "title": "Old title",
        }, headers=self.headers).json()
        r = self.client.patch(f"/api/listings/{created['id']}", json={
            "title": "  Teak offcuts  ", "description": " Dry under cover ",
            "address": " Peenya ", "price_per_unit": 80,
        }, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["title"], "Teak offcuts")
        self.assertEqual(r.json()["description"], "Dry under cover")
        self.assertEqual(r.json()["address"], "Peenya")
        self.assertEqual(r.json()["price_per_unit"], 80)
        blank = self.client.patch(f"/api/listings/{created['id']}", json={"title": "   "},
                                  headers=self.headers)
        self.assertEqual(blank.status_code, 422)


class TestPasswordPolicy(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def test_new_passwords_need_eight_characters(self):
        short = self.client.post("/api/auth/register", json={
            "name": "Asha", "email": "asha@example.com", "password": "1234567",
        })
        self.assertEqual(short.status_code, 422)
        ok = self.client.post("/api/auth/register", json={
            "name": "Asha", "email": "asha@example.com", "password": "12345678",
        })
        self.assertEqual(ok.status_code, 200)


class TestListingQueryBounds(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)

    def test_out_of_range_coordinates_are_refused(self):
        self.assertEqual(self.client.get("/api/listings?lat=500&lng=77").status_code, 422)

    def test_zero_radius_is_refused(self):
        self.assertEqual(self.client.get("/api/listings?max_distance_km=0").status_code, 422)

    def test_overlong_search_is_refused(self):
        self.assertEqual(self.client.get("/api/listings?q=" + "a" * 101).status_code, 422)


class TestAnalyzeHardening(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)

    def test_non_image_content_type_is_refused_before_reading(self):
        r = self.client.post(
            "/api/analyze",
            files={"file": ("x.pdf", io.BytesIO(b"%PDF-1.7"), "application/pdf")},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["model"], "rejected")
        self.assertIn("JPG", r.json()["error"])

    @mock.patch("app.main.detect_materials")
    def test_oversized_body_is_cut_before_analysis(self, detect):
        with mock.patch("app.main.MAX_UPLOAD_BYTES", 1024):
            r = self.client.post(
                "/api/analyze",
                files={"file": ("photo.jpg", io.BytesIO(b"x" * 5000), "image/jpeg")},
            )
        self.assertEqual(r.json()["model"], "rejected")
        detect.assert_not_called()

    def test_rate_limit_returns_429(self):
        from app import main
        with mock.patch.object(main, "ANALYZE_LIMIT", SlidingWindow(1, 60)):
            first = self.client.post(
                "/api/analyze",
                files={"file": ("p.jpg", io.BytesIO(b"no"), "image/jpeg")},
            )
            second = self.client.post(
                "/api/analyze",
                files={"file": ("p.jpg", io.BytesIO(b"no"), "image/jpeg")},
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)

    @mock.patch("app.main.detect_materials")
    def test_huge_pixel_count_is_rejected_before_decoding(self, detect):
        from app import main
        # 10x10 = 100 pixels; a tiny file can still declare giant dimensions
        with mock.patch.object(main, "MAX_IMAGE_PIXELS", 50):
            r = self.client.post(
                "/api/analyze",
                files={"file": ("p.jpg", io.BytesIO(photo()), "image/jpeg")},
            )
        self.assertEqual(r.json()["model"], "rejected")
        self.assertIn("pixels", r.json()["error"])
        detect.assert_not_called()

    def test_out_of_range_form_coordinates_are_refused(self):
        r = self.client.post(
            "/api/analyze",
            data={"lat": "500", "lng": "77"},
            files={"file": ("p.jpg", io.BytesIO(photo()), "image/jpeg")},
        )
        self.assertEqual(r.status_code, 422)


class TestUploadRoute(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_dir = main.UPLOAD_DIR
        main.UPLOAD_DIR = Path(self.tmp.name)
        (Path(self.tmp.name) / "abc123.jpg").write_bytes(b"\xff\xd8\xff")
        (Path(self.tmp.name) / "notes.txt").write_text("private")

    def tearDown(self):
        self.main.UPLOAD_DIR = self.real_dir
        self.tmp.cleanup()

    def test_only_generated_jpg_names_are_served(self):
        self.assertEqual(self.client.get("/uploads/abc123.jpg").status_code, 200)
        self.assertEqual(self.client.get("/uploads/notes.txt").status_code, 404)
        self.assertEqual(self.client.get("/uploads/.hidden.jpg").status_code, 404)


class TestHeadersAndCors(unittest.TestCase):
    def setUp(self):
        from app import main
        self.client = TestClient(main.app)

    def test_security_headers_are_present(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertEqual(r.headers["x-frame-options"], "DENY")
        self.assertEqual(r.headers["referrer-policy"], "no-referrer")

    def test_cors_does_not_allow_credentials_with_a_wildcard(self):
        r = self.client.get("/api/health", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-credentials", r.headers)


class TestPathGuard(unittest.TestCase):
    def test_delete_image_refuses_a_traversal_name(self):
        # the schema already blocks this string; this is the second lock, in
        # the function that touches the filesystem
        with tempfile.TemporaryDirectory() as tmp:
            real_dir = store.UPLOAD_DIR
            store.UPLOAD_DIR = Path(tmp)
            try:
                victim = Path(tmp).parent / "do-not-delete.txt"
                victim.write_text("x")
                store.delete_image(f"../{victim.name}")
                self.assertTrue(victim.exists())
            finally:
                store.UPLOAD_DIR = real_dir


class TestLimiter(unittest.TestCase):
    def test_allows_up_to_the_limit_then_blocks(self):
        limiter = SlidingWindow(2, 60)
        self.assertTrue(limiter.allow("a"))
        self.assertTrue(limiter.allow("a"))
        self.assertFalse(limiter.allow("a"))
        # a different client has its own budget
        self.assertTrue(limiter.allow("b"))


class TestPillowSurface(unittest.TestCase):
    def test_no_imagemath_keeps_cve_2026_137940_unreachable(self):
        # Pillow 13.0.0 has no fixed release yet; CI ignores only this CVE,
        # so importing ImageMath in app/ must fail the suite.
        app_dir = Path(__file__).resolve().parents[1] / "app"
        hits = [p.name for p in app_dir.rglob("*.py") if "ImageMath" in p.read_text()]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()

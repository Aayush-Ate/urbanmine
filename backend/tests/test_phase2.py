"""Phase 2: analysis cache, upload cleanup, and model reply validation."""
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from app.ai import vlm, vision
from app.ai.cache import AnalysisCache
from app.storage import store


def photo():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(10, 120, 60)).save(buf, format="JPEG")
    return buf.getvalue()


class TestAnalysisCache(unittest.TestCase):
    def test_hit_and_miss(self):
        cache = AnalysisCache(max_entries=2, ttl_s=0)
        cache.put("a", 1)
        self.assertEqual(cache.get("a"), 1)
        self.assertIsNone(cache.get("b"))

    def test_lru_evicts_the_oldest(self):
        cache = AnalysisCache(max_entries=2, ttl_s=0)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.get("a")
        cache.put("c", 3)
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("a"), 1)
        self.assertEqual(cache.get("c"), 3)

    def test_entries_expire(self):
        cache = AnalysisCache(max_entries=4, ttl_s=0.01)
        cache.put("a", 1)
        time.sleep(0.02)
        self.assertIsNone(cache.get("a"))

    def test_zero_size_disables_it(self):
        cache = AnalysisCache(max_entries=0)
        cache.put("a", 1)
        self.assertIsNone(cache.get("a"))


class TestVisionCache(unittest.TestCase):
    def setUp(self):
        vision._cache.clear()

    def tearDown(self):
        vision._cache.clear()

    def test_same_photo_is_only_sent_to_the_model_once(self):
        hosted = {
            "dets": [], "model": "vlm:test-model", "others": [],
            "is_site": False, "verification": {"checked": 0, "rejected": 0, "kept": 0},
        }
        env = {"VLM_API_KEY": "k", "VLM_MODEL": "test-model", "AI_PROVIDER": "auto"}
        with mock.patch.dict(os.environ, env):
            with mock.patch.object(vlm, "vlm_detect", return_value=hosted) as detect:
                first = vision.detect_materials(b"one-photo")
                second = vision.detect_materials(b"one-photo")
                third = vision.detect_materials(b"different-photo")
        self.assertEqual(detect.call_count, 2)
        self.assertEqual(first, second)
        self.assertEqual(len(third), 5)

    def test_a_failed_call_is_not_cached(self):
        env = {"VLM_API_KEY": "k", "VLM_MODEL": "test-model", "AI_PROVIDER": "auto"}
        with mock.patch.dict(os.environ, env):
            with mock.patch.object(vlm, "vlm_detect", return_value=None) as detect:
                vlm.last_error = "boom"
                for _ in range(2):
                    with self.assertRaises(vision.AnalysisUnavailable):
                        vision.detect_materials(b"broken-photo")
        self.assertEqual(detect.call_count, 2)


class TestPruneImages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.real_dir = store.UPLOAD_DIR
        self.real_db_url = store.DATABASE_URL
        self.real_data = store.DATA_FILE
        store.UPLOAD_DIR = Path(self.tmp.name)
        store.DATABASE_URL = ""
        self.now = time.time()
        self.old = self.now - 3600

    def tearDown(self):
        store.UPLOAD_DIR = self.real_dir
        store.DATABASE_URL = self.real_db_url
        store.DATA_FILE = self.real_data
        self.tmp.cleanup()

    def _file(self, name, mtime):
        path = Path(self.tmp.name) / name
        path.write_bytes(b"x")
        os.utime(path, (mtime, mtime))
        return path

    def test_only_old_unreferenced_generated_files_go(self):
        old_orphan = self._file("abc123.jpg", self.old)
        old_kept = self._file("keepme.jpg", self.old)
        fresh_orphan = self._file("fresh1.jpg", self.now)
        stray = self._file("notes.txt", self.old)
        removed = store.prune_images({"keepme.jpg"}, max_age_s=600, now=self.now)
        self.assertEqual(removed, 1)
        self.assertFalse(old_orphan.exists())
        self.assertTrue(old_kept.exists())
        self.assertTrue(fresh_orphan.exists())
        self.assertTrue(stray.exists())

    def test_negative_age_disables_the_sweep(self):
        path = self._file("abc123.jpg", self.old)
        self.assertEqual(store.prune_images(set(), -1, now=self.now), 0)
        self.assertTrue(path.exists())

    def test_prune_orphans_reads_references_from_the_store(self):
        from app.storage.cleanup import prune_orphans, referenced_fids
        self.assertEqual(
            referenced_fids({"listings": [
                {"image_url": "/uploads/a1.jpg", "thumb_url": "/uploads/ta1.jpg"},
                {"image_url": None},
            ]}),
            {"a1.jpg", "ta1.jpg"},
        )
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        store.save_db({"listings": [{"image_url": "/uploads/keepme.jpg"}],
                       "requests": [], "users": []})
        old_orphan = self._file("abc123.jpg", self.old)
        kept = self._file("keepme.jpg", self.old)
        self.assertEqual(prune_orphans(600, now=self.now), 1)
        self.assertFalse(old_orphan.exists())
        self.assertTrue(kept.exists())


class TestAnalyzePrunesOrphans(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.uploads = Path(self.tmp.name) / "uploads"
        self.uploads.mkdir()
        self.real_data = store.DATA_FILE
        self.real_main_dir = main.UPLOAD_DIR
        self.real_store_dir = store.UPLOAD_DIR
        self.real_hours = main.ORPHAN_UPLOAD_HOURS
        self.real_interval = main.ORPHAN_PRUNE_INTERVAL_S
        self.real_last = main._prune_last
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        main.UPLOAD_DIR = self.uploads
        store.UPLOAD_DIR = self.uploads
        main.ORPHAN_UPLOAD_HOURS = 0.001  # sweep files older than ~3.6 seconds
        # Monotonic clock starts near 0 on a fresh CI runner, so the real
        # one-hour throttle would skip the sweep entirely.
        main.ORPHAN_PRUNE_INTERVAL_S = 0.0
        main._prune_last = 0.0
        old = time.time() - 3600
        for name in ("oldorphan.jpg", "keptref.jpg"):
            path = self.uploads / name
            path.write_bytes(b"x")
            os.utime(path, (old, old))
        store.save_db({"listings": [{"id": "l1", "image_url": "/uploads/keptref.jpg"}],
                       "requests": [], "users": []})

    def tearDown(self):
        store.DATA_FILE = self.real_data
        self.main.UPLOAD_DIR = self.real_main_dir
        store.UPLOAD_DIR = self.real_store_dir
        self.main.ORPHAN_UPLOAD_HOURS = self.real_hours
        self.main.ORPHAN_PRUNE_INTERVAL_S = self.real_interval
        self.main._prune_last = self.real_last
        self.tmp.cleanup()

    @mock.patch("app.main.detect_materials")
    def test_analyze_sweeps_old_orphans_but_keeps_referenced_and_new(self, detect):
        detect.return_value = ([], "vlm:test", [], True,
                               {"checked": 0, "rejected": 0, "kept": 0})
        r = self.client.post(
            "/api/analyze",
            files={"file": ("p.jpg", io.BytesIO(photo()), "image/jpeg")},
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse((self.uploads / "oldorphan.jpg").exists())
        self.assertTrue((self.uploads / "keptref.jpg").exists())
        new_fid = r.json()["image_url"].rsplit("/", 1)[-1]
        self.assertTrue((self.uploads / new_fid).exists())


if __name__ == "__main__":
    unittest.main()

"""Tests for store.py save and load, using a temp dir. The real data.json is
never touched. Each test points DATA_FILE at its own file instead."""
import tempfile
import unittest
from pathlib import Path

from app.storage import store


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"

    def tearDown(self):
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def test_empty_db_shape(self):
        self.assertEqual(store.load_db(), {"listings": [], "requests": [], "users": []})

    def test_save_then_load_round_trip(self):
        db = {"listings": [{"id": "abc", "material": "Wood"}], "requests": [], "users": []}
        store.save_db(db)
        self.assertEqual(store.load_db(), db)

    def test_legacy_db_without_users_defaults_users_list(self):
        store.DATA_FILE.write_text('{"listings": [], "requests": []}')
        self.assertEqual(store.load_db(), {"listings": [], "requests": [], "users": []})

    def test_empty_db_stays_empty(self):
        # no starter listings: the marketplace only shows what users add
        self.assertEqual(store.load_db()["listings"], [])

    def test_save_writes_atomically_and_leaves_no_temp_file(self):
        # a crash mid-write used to truncate data.json, which load_db() then
        # read as an empty database; the write now lands via os.replace
        store.save_db({"listings": [{"id": "a"}], "requests": [], "users": []})
        names = [p.name for p in Path(self.tmp.name).iterdir()]
        self.assertEqual(names, ["data.json"])
        self.assertEqual(store.load_db()["listings"], [{"id": "a"}])


if __name__ == "__main__":
    unittest.main()

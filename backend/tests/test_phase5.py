"""Phase 5 production checks: row-locked transactions, shared limits, logs, backup."""
import importlib.util
import sys
import tempfile
import time
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.core.ratelimit import DbWindow, SlidingWindow, make_window
from app.storage import store


def _fake_psycopg():
    psycopg = types.ModuleType("psycopg")
    types_mod = types.ModuleType("psycopg.types")
    json_mod = types.ModuleType("psycopg.types.json")

    class Jsonb:
        def __init__(self, obj):
            self.obj = obj

    json_mod.Jsonb = Jsonb
    types_mod.json = json_mod
    psycopg.types = types_mod
    return {
        "psycopg": psycopg,
        "psycopg.types": types_mod,
        "psycopg.types.json": json_mod,
    }


class _FakeCursor:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeConn:
    def __init__(self, shared):
        self.shared = shared
        self.queries = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.autocommit = None

    def execute(self, sql, params=None):
        self.queries.append(sql)
        if "SELECT data" in sql:
            value = self.shared.get("db")
            return _FakeCursor((value,) if value is not None else None)
        if "INSERT INTO urbanmine_state" in sql and params:
            value = params[0]
            self.shared["db"] = value.obj if hasattr(value, "obj") else value
        return _FakeCursor()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class TestPostgresRowLock(unittest.TestCase):
    def test_one_transaction_reuses_connection_and_commits(self):
        shared = {"db": {"listings": [], "requests": [], "users": []}}
        conns = []

        def connect(autocommit=True):
            conn = _FakeConn(shared)
            conn.autocommit = autocommit
            conns.append(conn)
            return conn

        lock = store._PgRowLock()
        with mock.patch.object(store, "_pg_connect", side_effect=connect), \
                mock.patch.dict(sys.modules, _fake_psycopg()):
            with lock:
                db = store.load_db()
                self.assertEqual(len(conns), 1)
                self.assertFalse(conns[0].autocommit)
                db["listings"].append({"id": "a1"})
                store.save_db(db)
                with lock:  # nested use must not open a second connection
                    store.load_db()
                self.assertEqual(len(conns), 1)
        self.assertEqual(conns[0].commits, 1)
        self.assertEqual(conns[0].rollbacks, 0)
        self.assertTrue(conns[0].closed)
        self.assertEqual(shared["db"]["listings"], [{"id": "a1"}])

    def test_exception_rolls_back(self):
        shared = {"db": {"listings": [], "requests": [], "users": []}}
        conns = []

        def connect(autocommit=True):
            conn = _FakeConn(shared)
            conn.autocommit = autocommit
            conns.append(conn)
            return conn

        lock = store._PgRowLock()
        with mock.patch.object(store, "_pg_connect", side_effect=connect), \
                mock.patch.dict(sys.modules, _fake_psycopg()):
            with self.assertRaises(RuntimeError):
                with lock:
                    db = store.load_db()
                    db["listings"].append({"id": "rolled-back"})
                    store.save_db(db)
                    raise RuntimeError("boom")
        self.assertEqual(conns[0].rollbacks, 1)
        self.assertEqual(conns[0].commits, 0)
        self.assertTrue(conns[0].closed)


class TestSharedRateLimit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"

    def tearDown(self):
        store.DATA_FILE = self.real_data
        self.tmp.cleanup()

    def test_db_window_is_shared_and_persisted(self):
        first = DbWindow(limit=2, window_s=60)
        second = DbWindow(limit=2, window_s=60)
        self.assertTrue(first.allow("client-a"))
        self.assertTrue(second.allow("client-a"))
        self.assertFalse(first.allow("client-a"))
        self.assertTrue(first.allow("client-b"))
        self.assertIn("rate_limits", store.load_db())

    def test_db_window_entries_expire(self):
        window = DbWindow(limit=1, window_s=0.01)
        self.assertTrue(window.allow("k"))
        self.assertFalse(window.allow("k"))
        time.sleep(0.02)
        self.assertTrue(window.allow("k"))

    def test_make_window_picks_backend_from_store(self):
        with mock.patch.object(store, "DATABASE_URL", ""):
            self.assertIsInstance(make_window(2, 60), SlidingWindow)
        with mock.patch.object(store, "DATABASE_URL", "postgresql://example/db"):
            self.assertIsInstance(make_window(2, 60), DbWindow)


class TestRequestLog(unittest.TestCase):
    def test_health_gets_a_request_id_and_one_log_line(self):
        from app import main
        client = TestClient(main.app)
        with self.assertLogs("urbanmine.requests", level="INFO") as logs:
            r = client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        rid = r.headers.get("x-request-id")
        self.assertTrue(rid and len(rid) == 12)
        line = "\n".join(logs.output)
        self.assertIn("/api/health", line)
        self.assertIn(f"rid={rid}", line)

    def test_body_and_query_are_not_logged(self):
        from app import main
        client = TestClient(main.app)
        with self.assertLogs("urbanmine.requests", level="INFO") as logs:
            client.post("/api/auth/login", json={
                "email": "nobody@example.com", "password": "secret-password",
            })
        line = "\n".join(logs.output)
        self.assertNotIn("secret-password", line)
        self.assertNotIn("nobody@example.com", line)


class TestBackup(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "backup_script", Path(__file__).resolve().parents[2] / "scripts" / "backup.py"
        )
        self.backup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.backup)

    def test_json_backup_and_restore_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            data_file = tmp / "data.json"
            upload_dir = tmp / "uploads"
            upload_dir.mkdir()
            state = {
                "listings": [{"id": "l1", "title": "Bricks"}],
                "requests": [], "users": [{"id": "u1", "email": "a@example.com"}],
            }
            data_file.write_text(__import__("json").dumps(state))
            (upload_dir / "abc123.jpg").write_bytes(b"\xff\xd8photo")
            (upload_dir / "notes.txt").write_text("not a generated photo")

            target, removed = self.backup.make_backup(
                tmp / "backups", data_file=data_file, upload_dir=upload_dir,
                database_url="", include_images=True, keep=0, now=1_700_000_000,
            )
            self.assertTrue(target.exists())
            self.assertEqual(removed, [])
            with zipfile.ZipFile(target) as zf:
                names = set(zf.namelist())
                self.assertIn("state.json", names)
                self.assertIn("uploads/abc123.jpg", names)
                self.assertNotIn("uploads/notes.txt", names)

            restore_file = tmp / "restored" / "data.json"
            restore_dir = tmp / "restored" / "uploads"
            restored_state, count = self.backup.restore_backup(
                target, data_file=restore_file, upload_dir=restore_dir, database_url="",
            )
            self.assertEqual(restored_state, state)
            self.assertEqual(count, 1)
            self.assertEqual(restore_file.read_text(), __import__("json").dumps(state, indent=2))
            self.assertEqual((restore_dir / "abc123.jpg").read_bytes(), b"\xff\xd8photo")

    def test_retention_keeps_newest(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            for n in range(3):
                self.backup.write_archive(out, {"listings": []}, {}, now=1_700_000_000 + n)
            removed = self.backup.prune_backups(out, keep=1)
            self.assertEqual(len(removed), 2)
            self.assertEqual(len(list(out.glob("urbanmine-backup-*.zip"))), 1)


if __name__ == "__main__":
    unittest.main()

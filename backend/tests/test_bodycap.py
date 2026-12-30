"""The body cap: an oversized /api request is refused before the route parses it."""
import unittest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core.bodycap import BodyCapMiddleware


def make_app(cap=100):
    app = FastAPI()

    @app.post("/api/echo")
    async def echo(request: Request):
        return {"size": len(await request.body())}

    @app.post("/api/big")
    async def big(request: Request):
        return {"size": len(await request.body())}

    @app.post("/other")
    async def other(request: Request):
        return {"size": len(await request.body())}

    app.add_middleware(BodyCapMiddleware, default_cap=cap, overrides={"/api/big": 1000})
    return app


class TestBodyCap(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(make_app(100))

    def test_small_body_passes_through(self):
        r = self.client.post("/api/echo", content=b"x" * 50)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["size"], 50)

    def test_declared_length_over_cap_is_413(self):
        r = self.client.post("/api/echo", content=b"x" * 101)
        self.assertEqual(r.status_code, 413)
        self.assertIn("too large", r.json()["detail"])

    def test_streamed_body_without_length_is_also_capped(self):
        r = self.client.post("/api/echo", content=iter([b"x" * 60, b"x" * 60]))
        self.assertEqual(r.status_code, 413)

    def test_override_path_gets_its_own_cap(self):
        r = self.client.post("/api/big", content=b"x" * 500)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["size"], 500)

    def test_paths_outside_api_are_not_capped(self):
        r = self.client.post("/other", content=b"x" * 500)
        self.assertEqual(r.status_code, 200)

    def test_real_app_refuses_an_oversized_json_body(self):
        from app import main
        client = TestClient(main.app)
        r = client.post("/api/auth/login", content=b"{" + b" " * 1_100_000 + b"}",
                        headers={"content-type": "application/json"})
        self.assertEqual(r.status_code, 413)


if __name__ == "__main__":
    unittest.main()

"""Cap request bodies before FastAPI parses them.

FastAPI reads a multipart upload into memory or a spool file before the route
body runs, so the handler's `read(MAX_UPLOAD_BYTES + 1)` stopped the copy we
keep but not the whole body the server had already accepted. A caller could
still stream gigabytes at /api/analyze and have the server spool all of it.

This ASGI middleware buffers at most the cap for /api/* paths and answers 413
without reaching the route, the model or the database. The analyze cap is
deliberately larger than MAX_UPLOAD_BYTES: the route keeps its 200 + {error}
contract for a photo that is merely too big (the UI reads that field), and this
is only the outer ceiling that stops an absurd request.
"""

JSON_BODY_BYTES = 1_000_000

_REJECT_BODY = b'{"detail":"Request body is too large"}'


async def _reject(send):
    await send({
        "type": "http.response.start",
        "status": 413,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(_REJECT_BODY)).encode()),
            (b"x-content-type-options", b"nosniff"),
        ],
    })
    await send({"type": "http.response.body", "body": _REJECT_BODY})


class BodyCapMiddleware:
    """Refuse an over-cap body before the app sees it, declared length or streamed."""

    def __init__(self, app, default_cap=JSON_BODY_BYTES, overrides=None, prefix="/api/"):
        self.app = app
        self.default_cap = int(default_cap)
        self.overrides = {p: int(c) for p, c in (overrides or {}).items()}
        self.prefix = prefix

    def _cap_for(self, path):
        if path in self.overrides:
            return self.overrides[path]
        if path.startswith(self.prefix):
            return self.default_cap
        return None

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        cap = self._cap_for(scope.get("path", ""))
        if cap is None:
            return await self.app(scope, receive, send)

        # A declared length over the cap is refused before reading a byte.
        for name, value in scope.get("headers") or []:
            if name == b"content-length":
                try:
                    if int(value) > cap:
                        return await _reject(send)
                except ValueError:
                    pass

        chunks = []
        size = 0
        disconnected = False
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                disconnected = True
                break
            if message.get("type") != "http.request":
                break
            chunk = message.get("body") or b""
            size += len(chunk)
            if size > cap:
                return await _reject(send)
            if chunk:
                chunks.append(chunk)
            if not message.get("more_body", False):
                break

        body = b"".join(chunks)
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            if disconnected:
                return {"type": "http.disconnect"}
            return await receive()

        return await self.app(scope, replay, send)

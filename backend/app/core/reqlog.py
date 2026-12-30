"""One structured access-log line per request, plus an X-Request-ID header.

The line carries method, path, status, duration and a generated request id so a
slow or failing request can be matched with the client's report. Bodies, query
strings and Authorization headers are never logged (debug tokens and JWTs).
"""
import logging
import time
import uuid

log = logging.getLogger("urbanmine.requests")


class RequestLogMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        request_id = uuid.uuid4().hex[:12]
        status = {"code": 500}

        async def send_with_id(message):
            if message.get("type") == "http.response.start":
                status["code"] = message.get("status", 500)
                headers = list(message.get("headers") or [])
                headers.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            return await self.app(scope, receive, send_with_id)
        finally:
            path = scope.get("path", "")
            # Static images are the noisiest line and the least useful; log them
            # only when they failed.
            if not (path.startswith("/uploads/") and status["code"] < 400):
                log.info(
                    "%s %s %s %.0fms rid=%s",
                    scope.get("method", "-"), path, status["code"],
                    (time.perf_counter() - started) * 1000, request_id,
                )

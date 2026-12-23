"""What every API request goes through, as one plain ASGI middleware (so streamed responses,
such as the live build log, pass through untouched):

- a request id, taken from a trusted proxy's X-Request-ID or made here, returned in a header;
- cross-site protection: unsafe requests from origins outside PWEB_ALLOWED_ORIGINS are refused;
- a body size limit, enforced on Content-Length and again while the body is read;
- security headers and Cache-Control: no-store unless a response sets its own;
- request metrics, and one log line per request without the query string (which can carry an
  OAuth code), instead of Uvicorn's access log.
"""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import metrics
from app.core.config import Settings
from app.core.errors import error_response

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
WEBHOOK_PREFIX = "/api/webhooks/"
WEBHOOK_MAX_BYTES = 5 * 1024 * 1024
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
# Polled by Docker every few seconds; logged only at debug level.
_QUIET = ("/api/health/",)

logger = logging.getLogger("pweb.http")


class BodyTooLarge(HTTPException):
    def __init__(self) -> None:
        super().__init__(413, "The request body is too large.")


class PlatformMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        headers = Headers(scope=scope)
        incoming = headers.get("x-request-id", "")
        request_id = incoming if _REQUEST_ID.match(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        method: str = scope["method"]
        path: str = scope["path"]
        outcome = {"status": 500, "first_byte": None}

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                outcome["status"] = message["status"]
                outcome["first_byte"] = time.perf_counter()
                response_headers = MutableHeaders(scope=message)
                # A response that sets its own policy keeps it: the live log stream adds
                # no-transform, without which the dashboard's proxy would buffer it.
                if "cache-control" not in response_headers:
                    response_headers["cache-control"] = "no-store"
                response_headers["x-content-type-options"] = "nosniff"
                response_headers["x-frame-options"] = "DENY"
                response_headers["referrer-policy"] = "no-referrer"
                response_headers["cross-origin-resource-policy"] = "same-origin"
                response_headers["x-request-id"] = request_id
            await send(message)

        try:
            origin = headers.get("origin")
            # Browsers send Origin with every unsafe request, so this stops cross-site ones.
            if (
                method not in SAFE_METHODS
                and origin is not None
                and origin not in self.settings.allowed_origins
            ):
                response = error_response(403, "bad_origin", "This origin may not call the API.")
                await response(scope, receive, send_with_headers)
                return

            limit = (
                WEBHOOK_MAX_BYTES
                if path.startswith(WEBHOOK_PREFIX)
                else self.settings.max_request_bytes
            )
            declared = headers.get("content-length", "")
            if declared.isdigit() and int(declared) > limit:
                response = error_response(413, "too_large", "The request body is too large.")
                await response(scope, receive, send_with_headers)
                return

            received = 0

            async def limited_receive() -> Message:
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > limit:
                        raise BodyTooLarge
                return message

            await self.app(scope, limited_receive, send_with_headers)
        finally:
            end = outcome["first_byte"] or time.perf_counter()
            self._observe(scope, method, path, int(outcome["status"]), end - started, request_id)

    def _observe(
        self, scope: Scope, method: str, path: str, status: int, seconds: float, request_id: str
    ) -> None:
        route = getattr(scope.get("route"), "path", None) or "unmatched"
        # Routers are included under /api, and their routes keep paths relative to it.
        if route != "unmatched" and path.startswith("/api/") and not route.startswith("/api"):
            route = "/api" + route
        if path.startswith("/api/"):
            labels = (("method", method), ("route", route), ("status", str(status)))
            metrics.HTTP_REQUESTS.inc(labels)
            metrics.HTTP_DURATION.observe(seconds, (("route", route),))
        client = scope.get("client")
        level = logging.DEBUG if path.startswith(_QUIET) and status < 400 else logging.INFO
        if status >= 500:
            level = logging.WARNING
        logger.log(
            level,
            "%s %s %s %.1fms",
            method,
            path,
            status,
            seconds * 1000,
            extra={
                "method": method,
                "path": path,
                "route": route,
                "status": status,
                "duration_ms": round(seconds * 1000, 1),
                "request_id": request_id,
                "client": client[0] if client else None,
            },
        )

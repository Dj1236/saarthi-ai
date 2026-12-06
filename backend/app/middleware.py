"""Request context middleware: request ID, security headers, access log, crash envelope.

Pure ASGI (not BaseHTTPMiddleware) so an unhandled exception still produces the
error envelope with the request ID, instead of Starlette's plain-text 500.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import error_body
from app.logging import request_id_var

log = logging.getLogger("saarthi.http")

_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
_DOCS_PATHS = ("/api/docs", "/api/redoc")
_API_CSP = "default-src 'none'; frame-ancestors 'none'"
# Swagger UI loads its assets from jsdelivr; only the docs page gets this policy.
_DOCS_CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; "
    "connect-src 'self'; frame-ancestors 'none'"
)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, allowed_hosts: list[str]) -> None:
        self.app = app
        self.allowed_hosts = frozenset(allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        incoming = headers.get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _VALID_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        path: str = scope["path"]
        csp = _DOCS_CSP if path.startswith(_DOCS_PATHS) else _API_CSP
        status = 500
        started = False
        t0 = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                response_headers = list(message.get("headers", []))
                response_headers += [
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (b"content-security-policy", csp.encode()),
                ]
                message["headers"] = response_headers
            await send(message)

        async def send_error(status_code: int, code: str, message: str) -> None:
            body = json.dumps(error_body(code, message)).encode()
            await send_wrapper(
                {
                    "type": "http.response.start",
                    "status": status_code,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send_wrapper({"type": "http.response.body", "body": body})

        try:
            # Host allowlist blocks DNS rebinding against the unauthenticated local API (T19).
            host = headers.get(b"host", b"").decode("latin-1").rsplit(":", 1)[0]
            if host not in self.allowed_hosts:
                await send_error(400, "invalid_host", "Host header not allowed.")
            else:
                await self.app(scope, receive, send_wrapper)
        except Exception:
            log.exception("unhandled_exception", extra={"path": path})
            if not started:
                await send_error(500, "internal_error", "An internal error occurred.")
        finally:
            # Path only: query strings may carry user search terms.
            log.info(
                "request",
                extra={
                    "method": scope["method"],
                    "path": path,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                },
            )
            request_id_var.reset(token)

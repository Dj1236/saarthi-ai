"""Request context middleware: request ID, security headers, access log, crash envelope.

Pure ASGI (not BaseHTTPMiddleware) so an unhandled exception still produces the
error envelope with the request ID, instead of Starlette's plain-text 500.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid

from starlette.exceptions import HTTPException as StarletteHTTPException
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


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Upload endpoints: new document, and new version of a document.
_UPLOAD_PATH = re.compile(r"/api/documents(/[^/]+/versions)?/?")


class BodyTooLargeError(StarletteHTTPException):
    # An HTTPException so FastAPI's body parser re-raises it instead of mapping it to 400.
    def __init__(self) -> None:
        super().__init__(413, "Request body exceeds the size limit.")


class RequestContextMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        allowed_hosts: list[str],
        max_body_bytes: int,
        allowed_origins: list[str] | None = None,
        max_concurrent_uploads: int | None = None,
    ) -> None:
        self.app = app
        self.allowed_hosts = frozenset(allowed_hosts)
        self.max_body_bytes = max_body_bytes
        self.allowed_origins = frozenset(allowed_origins or ())
        self.max_concurrent_uploads = max_concurrent_uploads
        self.active_uploads = 0
        self._uploads_lock = threading.Lock()

    def _acquire_upload(self) -> bool:
        with self._uploads_lock:
            if (
                self.max_concurrent_uploads is not None
                and self.active_uploads >= self.max_concurrent_uploads
            ):
                return False
            self.active_uploads += 1
            return True

    def _release_upload(self) -> None:
        with self._uploads_lock:
            self.active_uploads -= 1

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

        # Streaming body cap (T3): counted as bytes arrive, before multipart parsing buffers
        # anything, so an oversized upload never fills the disk.
        declared = headers.get(b"content-length", b"")
        received = 0

        async def receive_limited() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    raise BodyTooLargeError
            return message

        try:
            if declared.isdigit() and int(declared) > self.max_body_bytes:
                await send_error(413, "file_too_large", "Request body exceeds the size limit.")
                return
            # Host allowlist blocks DNS rebinding against the unauthenticated local API (T19).
            host_header = headers.get(b"host", b"").decode("latin-1")
            host = host_header.rsplit(":", 1)[0]
            origin = headers.get(b"origin")
            if host not in self.allowed_hosts:
                await send_error(400, "invalid_host", "Host header not allowed.")
            elif (
                # Cross-site writes (T20): a multipart POST is a CORS "simple request", so any
                # web page could send one without a preflight. No Origin means a non-browser.
                scope["method"] not in SAFE_METHODS
                and origin is not None
                and origin.decode("latin-1") not in self.allowed_origins | {f"http://{host_header}"}
            ):
                await send_error(403, "forbidden_origin", "Cross-origin request not allowed.")
            elif (
                # Simultaneous-upload cap (T16): taken before the body is read, so each
                # admitted upload is bounded by the body cap and rejected ones use no disk.
                is_upload := scope["method"] == "POST" and bool(_UPLOAD_PATH.fullmatch(path))
            ) and not self._acquire_upload():
                await send_error(
                    429, "too_many_uploads", "Too many uploads in progress; try again shortly."
                )
            else:
                try:
                    await self.app(scope, receive_limited, send_wrapper)
                finally:
                    # Runs on success, error, client disconnect and task cancellation.
                    if is_upload:
                        self._release_upload()
        except BodyTooLargeError:
            if not started:
                await send_error(413, "file_too_large", "Request body exceeds the size limit.")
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

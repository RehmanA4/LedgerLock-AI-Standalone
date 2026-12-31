"""Single-process controls for the public synthetic demonstration."""

import hashlib
import logging
import os
import re
import secrets
from threading import Lock
from time import monotonic

from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

OPERATOR_COOKIE = "__Host-ledgerlock-operator"
OPERATOR_TTL = 3600
PUBLIC_DEMO_COOKIE = "__Host-ledgerlock-public-demo"
HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
LOGGER = logging.getLogger(__name__)


class PublicControls:
    def __init__(self):
        self.hosts = [part.strip().lower() for part in os.environ.get("LEDGERLOCK_ALLOWED_HOSTS", "").split(",")]
        if not all(HOST.fullmatch(host) for host in self.hosts):
            raise ValueError("Set LEDGERLOCK_ALLOWED_HOSTS to exact hostnames without schemes or ports")
        self.live_enabled = os.environ.get("LEDGERLOCK_ENABLE_LIVE") == "1"
        self.operator_digest = os.environ.get("LEDGERLOCK_OPERATOR_CODE_SHA256", "")
        if self.live_enabled and not re.fullmatch(r"[0-9a-f]{64}", self.operator_digest):
            raise ValueError("Public live AI requires LEDGERLOCK_OPERATOR_CODE_SHA256")
        self.public_demo_enabled = os.environ.get("LEDGERLOCK_ENABLE_PUBLIC_DEMO") == "1"
        self.public_demo_budget = 0
        if self.public_demo_enabled:
            budget = os.environ.get("LEDGERLOCK_PUBLIC_DEMO_DAILY_REQUEST_BUDGET", "120")
            if not re.fullmatch(r"[1-9][0-9]{0,3}", budget) or int(budget) > 1000:
                raise ValueError("Set LEDGERLOCK_PUBLIC_DEMO_DAILY_REQUEST_BUDGET to an integer from 1 to 1000")
            self.public_demo_budget = int(budget)
        self.operators: dict[str, float] = {}
        self.minute = -1
        self.counts: dict[tuple[str, str], int] = {}
        self.rate_lock = Lock()

    def allow(self, bucket: str, identity: str, limit: int) -> bool:
        with self.rate_lock:
            minute = int(monotonic() // 60)
            if minute != self.minute:
                self.minute = minute
                self.counts.clear()
            key = (bucket, identity)
            count = self.counts.get(key, 0)
            if count >= limit or (count == 0 and len(self.counts) >= 4096):
                return False
            self.counts[key] = count + 1
            return True

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()

    def log_in(self, code: str) -> str | None:
        if (not self.live_enabled or not re.fullmatch(r"[A-Za-z0-9_-]{43}", code)
                or not secrets.compare_digest(self._digest(code), self.operator_digest)):
            return None
        timestamp = monotonic()
        self.operators = {key: expiry for key, expiry in self.operators.items() if expiry > timestamp}
        if len(self.operators) >= 32:
            return None
        token = secrets.token_urlsafe(32)
        self.operators[self._digest(token)] = timestamp + OPERATOR_TTL
        return token

    def is_operator(self, token: str) -> bool:
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
                    and self.operators.get(self._digest(token), 0) > monotonic())

    def log_out(self, token: str) -> None:
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            self.operators.pop(self._digest(token), None)


class ProductionBoundary:
    def __init__(self, app, controls: PublicControls):
        self.app = TrustedHostMiddleware(app, allowed_hosts=controls.hosts, www_redirect=False)
        self.controls = controls
        self.in_flight = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def secured(event):
            nonlocal started
            if event["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=event)
                headers["Cache-Control"] = "no-store"
                headers["Content-Security-Policy"] = ("default-src 'self'; object-src 'none'; base-uri 'none'; "
                                                      "frame-ancestors 'none'; form-action 'self'")
                headers["Strict-Transport-Security"] = "max-age=31536000"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                # no-referrer makes a browser serialize Origin as null for navigation form POSTs.
                operator_form = scope["method"] == "GET" and scope["path"] == "/operator" and event["status"] == 200
                headers["Referrer-Policy"] = "same-origin" if operator_form else "no-referrer"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
                headers["Cross-Origin-Resource-Policy"] = "same-origin"
            await send(event)

        async def reject(status, detail):
            headers = {"Retry-After": "60"} if status == 429 else None
            await JSONResponse({"detail": detail}, status_code=status, headers=headers)(scope, receive, secured)

        headers = Headers(scope=scope)
        authority = headers.get("host", "").lower()
        host, colon, port = authority.partition(":")
        if host not in self.controls.hosts or (colon and not re.fullmatch(r"[0-9]{1,5}", port)):
            await reject(400, "invalid host")
            return
        path, method = scope["path"], scope["method"]
        origin = headers.get("origin")
        if method == "POST" and ((origin is not None and origin != f"https://{authority}")
                                 or (path.startswith("/operator") and origin != f"https://{authority}")):
            await reject(403, "origin is not authorized")
            return
        if path in {"/healthz", "/readyz"}:
            if not self.controls.allow("probes", "all", 240):
                await reject(429, "probe rate exceeded")
                return
        else:
            # Use the socket peer only. Proxy-facing deployments may share this allowance.
            peer = (scope.get("client") or ("unknown", 0))[0]
            allow = self.controls.allow
            if not (allow("http", "all", 1800) and allow("peer", peer, 900)):
                await reject(429, "request rate exceeded")
                return
            if method == "POST" and path == "/api/sessions" and not allow("sessions", "all", 60):
                await reject(429, "session creation rate exceeded")
                return
            if method == "POST" and path == "/operator" and not (allow("login", "all", 16) and allow("login_peer", peer, 8)):
                await reject(429, "operator login rate exceeded")
                return

        if self.in_flight >= 64:
            await reject(429, "request concurrency exceeded")
            return
        self.in_flight += 1
        try:
            await self.app(scope, receive, secured)
        except Exception:
            LOGGER.error("LedgerLock request or background execution failed")
            if not started:
                await reject(500, "internal service error")
        finally:
            self.in_flight -= 1

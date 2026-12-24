"""Security middleware: HTTP security headers and sliding-window API rate limiting."""

from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

STRICT_CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "require-trusted-types-for 'script'",
    ]
)

DOCS_CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
        "img-src 'self' data: https://fastapi.tiangolo.com",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)


def parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_cors_origins(raw: str | None = None) -> list[str]:
    """Parse comma-separated CORS origins; rejects wildcards for safety."""
    value = raw if raw is not None else os.getenv("CORS_ORIGINS", "")
    origins: list[str] = []
    for item in value.split(","):
        cleaned = item.strip()
        if cleaned and cleaned != "*":
            origins.append(cleaned)
    return origins


def extract_client_ip(
    headers: Mapping[str, str],
    client_host: str | None,
    *,
    trust_proxy_headers: bool = False,
) -> str:
    """Resolve client IP safely behind a single trusted reverse proxy (Nginx/Caddy).

    Prefers ``X-Real-IP`` (overwritten by the reverse proxy from ``$remote_addr``),
    then falls back to the rightmost entry in ``X-Forwarded-For`` (appended by the
    reverse proxy) rather than the leftmost client-spoofable entry.
    """
    if trust_proxy_headers:
        lowered = {key.lower(): value for key, value in headers.items()}
        real_ip = lowered.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
        forwarded = lowered.get("x-forwarded-for", "")
        if forwarded:
            hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
            if hops:
                return hops[-1]
    return client_host or "unknown"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach defense-in-depth browser security headers to every HTTP response."""

    def __init__(self, app, *, enable_hsts: bool = False, trust_proxy_headers: bool = False) -> None:
        super().__init__(app)
        self._enable_hsts = enable_hsts
        self._trust_proxy_headers = trust_proxy_headers

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)

        is_docs = request.url.path in {"/docs", "/redoc", "/openapi.json"}
        response.headers["Content-Security-Policy"] = DOCS_CSP if is_docs else STRICT_CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = (
            "camera=(), geolocation=(), microphone=(), payment=()"
        )
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"

        proto = (
            request.headers.get("x-forwarded-proto", "")
            if self._trust_proxy_headers
            else request.url.scheme
        )
        if self._enable_hsts or proto.lower() == "https":
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )

        return response


class SlidingWindowRateLimiter:
    """Thread-safe bounded in-memory sliding-window rate limiter."""

    def __init__(
        self,
        max_requests: int = 60,
        window_seconds: int = 60,
        max_tracked_keys: int = 10000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_tracked_keys = max_tracked_keys
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def check(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if self.max_requests <= 0:
            return True, 0

        ts = now if now is not None else time.monotonic()
        cutoff = ts - self.window_seconds

        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                while len(self._buckets) >= self.max_tracked_keys:
                    self._buckets.popitem(last=False)
                bucket = deque()
                self._buckets[key] = bucket
            else:
                self._buckets.move_to_end(key)

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (ts - bucket[0])) + 1)
                return False, retry_after

            bucket.append(ts)
            return True, 0


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Apply per-IP sliding-window rate limiting on /api/ routes (excluding /api/health)."""

    def __init__(
        self,
        app,
        limiter: SlidingWindowRateLimiter,
        *,
        trust_proxy_headers: bool = False,
    ) -> None:
        super().__init__(app)
        self._limiter = limiter
        self._trust_proxy_headers = trust_proxy_headers

    def _client_ip(self, request: Request) -> str:
        client_host = request.client.host if request.client else None
        return extract_client_ip(
            request.headers,
            client_host,
            trust_proxy_headers=self._trust_proxy_headers,
        )

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        path = request.url.path
        if path.startswith("/api/") and path != "/api/health":
            allowed, retry_after = self._limiter.check(self._client_ip(request))
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Trop de requêtes. Veuillez patienter quelques secondes avant de réessayer."
                    },
                    headers={"Retry-After": str(retry_after)},
                )
        return await call_next(request)

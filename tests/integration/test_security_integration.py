"""Security integration and static hygiene tests for VPS readiness."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import main
from backend.security import (
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
)
from tests.conftest import build_synthetic_history

pytestmark = [pytest.mark.integration, pytest.mark.security]

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"


def test_security_headers_present_on_html_and_api(api_client: TestClient) -> None:
    for path in ("/", "/api/health", "/api/stocks/popular"):
        resp = api_client.get(path)
        assert resp.status_code == 200

        csp = resp.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "object-src 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "require-trusted-types-for 'script'" in csp

        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert resp.headers.get("cross-origin-opener-policy") == "same-origin"
        assert resp.headers.get("cross-origin-resource-policy") == "same-origin"
        assert "camera=()" in resp.headers.get("permissions-policy", "")


def test_no_wildcard_cors_header_by_default(api_client: TestClient) -> None:
    resp = api_client.get("/api/stocks/popular", headers={"Origin": "https://evil.example"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") != "*"
    assert resp.headers.get("access-control-allow-origin") is None


@pytest.mark.parametrize(
    "payload",
    [
        "<script>alert(1)</script>",
        "OR.PA;cat /etc/passwd",
        "..%2F..%2Fetc%2Fpasswd",
        "OR.PA' OR '1'='1",
    ],
)
def test_malicious_ticker_payloads_rejected(api_client: TestClient, payload: str) -> None:
    resp = api_client.get(f"/api/stocks/{payload}/regression")
    assert resp.status_code in (404, 422)
    # Response must be JSON, never HTML executing scripts
    assert "application/json" in resp.headers.get("content-type", "")


def test_api_rate_limiting_triggers_429_with_retry_after(
    api_client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(
        main.market_service,
        "get_history",
        lambda sym, interval="1wk": build_synthetic_history(sym),
    )
    original_max = main.rate_limiter.max_requests
    main.rate_limiter.max_requests = 3
    main.rate_limiter.reset()
    try:
        for _ in range(3):
            ok = api_client.get("/api/stocks/popular")
            assert ok.status_code == 200

        blocked = api_client.get("/api/stocks/popular")
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1

        # /api/health must remain exempt from rate limiting for VPS/Docker healthchecks
        health = api_client.get("/api/health")
        assert health.status_code == 200
    finally:
        main.rate_limiter.max_requests = original_max
        main.rate_limiter.reset()


def test_trusted_proxy_rate_limit_resists_xff_spoofing_and_sets_hsts() -> None:
    proxy_app = FastAPI()
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
    proxy_app.add_middleware(RateLimitMiddleware, limiter=limiter, trust_proxy_headers=True)
    proxy_app.add_middleware(
        SecurityHeadersMiddleware,
        enable_hsts=False,
        trust_proxy_headers=True,
    )

    @proxy_app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"pong": "ok"}

    client = TestClient(proxy_app)

    # Attacker sends a different spoofed leftmost IP on every request, while proxy appends real IP 203.0.113.9
    r1 = client.get(
        "/api/ping",
        headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.9", "X-Forwarded-Proto": "https"},
    )
    r2 = client.get(
        "/api/ping",
        headers={"X-Forwarded-For": "198.51.100.2, 203.0.113.9", "X-Forwarded-Proto": "https"},
    )
    r3 = client.get(
        "/api/ping",
        headers={"X-Forwarded-For": "198.51.100.3, 203.0.113.9", "X-Forwarded-Proto": "https"},
    )

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert "max-age=31536000" in r1.headers.get("strict-transport-security", "")

    # Another real IP via X-Real-IP still has its own quota
    other = client.get("/api/ping", headers={"X-Real-IP": "203.0.113.55"})
    assert other.status_code == 200


def test_frontend_has_no_dangerous_dom_sinks_or_inline_scripts() -> None:
    js_files = list((FRONTEND_DIR / "js").glob("*.js"))
    assert js_files

    forbidden_js_patterns = (
        ".innerHTML",
        ".outerHTML",
        "document.write(",
        "eval(",
        "new Function(",
    )
    for js_file in js_files:
        content = js_file.read_text(encoding="utf-8")
        for pattern in forbidden_js_patterns:
            assert pattern not in content, f"Dangerous sink {pattern!r} found in {js_file.name}"

    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    assert "onclick=" not in html.lower()
    assert "onerror=" not in html.lower()
    assert "javascript:" not in html.lower()


def test_docker_readonly_yfinance_cache_is_configured() -> None:
    dockerfile = (ROOT_DIR / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    assert "XDG_CACHE_HOME=/tmp/.cache" in dockerfile
    assert "XDG_CACHE_HOME=/tmp/.cache" in compose
    assert "read_only: true" in compose

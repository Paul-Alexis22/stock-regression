"""Unit tests for security helpers and SlidingWindowRateLimiter."""

from __future__ import annotations

import pytest

from backend.security import (
    SlidingWindowRateLimiter,
    extract_client_ip,
    parse_bool_env,
    parse_cors_origins,
)

pytestmark = [pytest.mark.unit, pytest.mark.security]


def test_parse_cors_origins_rejects_wildcard_and_blanks() -> None:
    assert parse_cors_origins("") == []
    assert parse_cors_origins("*") == []
    assert parse_cors_origins("https://bourse.example.com, *, https://app.example.com ") == [
        "https://bourse.example.com",
        "https://app.example.com",
    ]


def test_parse_bool_env(monkeypatch) -> None:
    monkeypatch.delenv("TEST_FLAG", raising=False)
    assert parse_bool_env("TEST_FLAG", default=False) is False
    assert parse_bool_env("TEST_FLAG", default=True) is True

    monkeypatch.setenv("TEST_FLAG", "true")
    assert parse_bool_env("TEST_FLAG", default=False) is True

    monkeypatch.setenv("TEST_FLAG", "0")
    assert parse_bool_env("TEST_FLAG", default=True) is False


def test_extract_client_ip_ignores_proxy_headers_when_untrusted() -> None:
    headers = {"X-Real-IP": "203.0.113.10", "X-Forwarded-For": "198.51.100.1, 203.0.113.10"}
    assert extract_client_ip(headers, "127.0.0.1", trust_proxy_headers=False) == "127.0.0.1"
    assert extract_client_ip(headers, None, trust_proxy_headers=False) == "unknown"


def test_extract_client_ip_prefers_x_real_ip_and_resists_xff_spoofing() -> None:
    # X-Real-IP (set by Nginx/Caddy from $remote_addr) takes priority over X-Forwarded-For
    headers_real = {
        "X-Real-IP": "203.0.113.42",
        "X-Forwarded-For": "1.1.1.1, 203.0.113.42",
    }
    assert extract_client_ip(headers_real, "127.0.0.1", trust_proxy_headers=True) == "203.0.113.42"

    # Without X-Real-IP, rightmost hop (appended by reverse proxy) is used instead of spoofed leftmost IP
    headers_spoofed = {"X-Forwarded-For": "198.51.100.99, 203.0.113.42"}
    assert (
        extract_client_ip(headers_spoofed, "127.0.0.1", trust_proxy_headers=True)
        == "203.0.113.42"
    )

    # Empty proxy headers fall back cleanly to socket peer or "unknown"
    assert extract_client_ip({"X-Forwarded-For": " , "}, "127.0.0.1", trust_proxy_headers=True) == "127.0.0.1"
    assert extract_client_ip({}, None, trust_proxy_headers=True) == "unknown"


def test_sliding_window_rate_limiter_enforces_and_recovers() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=60, max_tracked_keys=5)

    assert limiter.check("1.2.3.4", now=100.0) == (True, 0)
    assert limiter.check("1.2.3.4", now=110.0) == (True, 0)
    assert limiter.check("1.2.3.4", now=120.0) == (True, 0)

    allowed, retry_after = limiter.check("1.2.3.4", now=125.0)
    assert allowed is False
    assert retry_after >= 35

    # Different IP is unaffected
    assert limiter.check("5.6.7.8", now=125.0) == (True, 0)

    # Once first timestamp ages out (> 160.0), request is allowed again
    assert limiter.check("1.2.3.4", now=161.0) == (True, 0)


def test_rate_limiter_bounds_tracked_keys_to_prevent_memory_dos() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60, max_tracked_keys=3)
    for i in range(10):
        limiter.check(f"10.0.0.{i}", now=100.0)
    assert len(limiter._buckets) == 3

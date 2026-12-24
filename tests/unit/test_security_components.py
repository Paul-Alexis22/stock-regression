"""Unit tests for security helpers and SlidingWindowRateLimiter."""

from __future__ import annotations

import pytest

from backend.security import (
    SlidingWindowRateLimiter,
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

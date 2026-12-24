"""Shared pytest fixtures for unit, integration, and security tests."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.market_data import CachedHistory
from backend.regression import PriceObservation


@pytest.fixture(autouse=True)
def reset_runtime_state() -> None:
    """Ensure cache and rate limiter start clean for every test."""
    main.market_service.clear_cache()
    main.rate_limiter.reset()


@pytest.fixture
def api_client() -> TestClient:
    return TestClient(main.app)


def build_synthetic_history(
    symbol: str = "OR.PA",
    *,
    name: str = "L'Oréal",
    exchange: str = "Euronext Paris",
    currency: str = "EUR",
    start: date = date(1992, 1, 6),
    weeks: int = 1820,
    close_growth: float = 0.095,
    adj_growth: float = 0.115,
    wave_amplitude: float = 0.15,
) -> CachedHistory:
    """Create a deterministic multi-decade synthetic stock history."""
    close_series: list[PriceObservation] = []
    adj_series: list[PriceObservation] = []

    for week in range(weeks):
        obs_date = start + timedelta(days=week * 7)
        t = (week * 7) / 365.25
        wave = math.exp(wave_amplitude * math.sin(week * 0.12))
        close_p = 20.0 * math.exp(close_growth * t) * wave
        adj_p = 12.0 * math.exp(adj_growth * t) * wave
        close_series.append(PriceObservation(obs_date=obs_date, price=close_p))
        adj_series.append(PriceObservation(obs_date=obs_date, price=adj_p))

    return CachedHistory(
        symbol=symbol,
        name=name,
        exchange=exchange,
        currency=currency,
        close_series=close_series,
        adj_close_series=adj_series,
        fetched_at=999_999_999.0,
    )

"""Unit tests for the Hiboo-style log-linear and linear regression engine."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from backend.regression import PriceObservation, classify_valuation, compute_regression


def _make_exponential_series(
    years: int = 10,
    annual_growth: float = 0.10,
    start_price: float = 50.0,
    step_days: int = 7,
) -> list[PriceObservation]:
    start = date(2016, 1, 1)
    total_days = int(years * 365.25)
    beta = math.log(1.0 + annual_growth)
    obs: list[PriceObservation] = []
    d = 0
    while d <= total_days:
        t = d / 365.25
        price = start_price * math.exp(beta * t)
        obs.append(PriceObservation(obs_date=start + timedelta(days=d), price=price))
        d += step_days
    return obs


def test_log_regression_recovers_exact_cagr_on_noiseless_series() -> None:
    obs = _make_exponential_series(years=10, annual_growth=0.12, start_price=100.0)
    metrics, series = compute_regression(obs, mode="log", requested_years=10)

    assert metrics.cagr_pct == pytest.approx(12.0, abs=0.02)
    assert metrics.r_squared == pytest.approx(1.0, abs=1e-4)
    assert metrics.sigma == pytest.approx(0.0, abs=1e-4)
    assert metrics.deviation_pct == pytest.approx(0.0, abs=0.05)
    assert metrics.z_score == pytest.approx(0.0, abs=0.01)
    assert len(series) == len(obs)


def test_log_regression_bands_and_zscore_with_oscillation() -> None:
    obs = _make_exponential_series(years=20, annual_growth=0.08, start_price=40.0)
    # Apply deterministic multiplicative oscillation around the exponential trend
    perturbed: list[PriceObservation] = []
    for i, item in enumerate(obs):
        factor = math.exp(0.18 * math.sin(i * 0.25))
        perturbed.append(PriceObservation(obs_date=item.obs_date, price=item.price * factor))

    metrics, series = compute_regression(perturbed, mode="log", requested_years=20)

    assert metrics.cagr_pct == pytest.approx(8.0, abs=0.5)
    assert 0.85 < metrics.r_squared < 1.0
    assert metrics.sigma > 0.10
    assert metrics.band_1s_up_pct is not None and metrics.band_1s_up_pct > 0
    assert metrics.band_1s_down_pct is not None and metrics.band_1s_down_pct < 0

    # Verify multiplicative band symmetry in log space at every point
    for pt in series:
        assert pt.upper_2s > pt.upper_1s > pt.regression > pt.lower_1s > pt.lower_2s
        ratio_up = pt.upper_1s / pt.regression
        ratio_down = pt.regression / pt.lower_1s
        assert ratio_up == pytest.approx(ratio_down, rel=1e-2)


def test_linear_regression_recovers_exact_slope() -> None:
    start = date(2016, 1, 1)
    obs = [
        PriceObservation(obs_date=start + timedelta(days=i * 30), price=100.0 + 15.0 * (i * 30 / 365.25))
        for i in range(120)
    ]
    metrics, _ = compute_regression(obs, mode="linear", requested_years=10)

    assert metrics.slope == pytest.approx(15.0, abs=0.05)
    assert metrics.r_squared == pytest.approx(1.0, abs=1e-4)
    assert metrics.sigma == pytest.approx(0.0, abs=1e-4)


def test_classify_valuation_zones() -> None:
    assert classify_valuation(-1.8)[0] == "deep_discount"
    assert classify_valuation(-1.0)[0] == "discount"
    assert classify_valuation(0.2)[0] == "fair"
    assert classify_valuation(1.1)[0] == "premium"
    assert classify_valuation(2.0)[0] == "deep_premium"


def test_insufficient_observations_raises_value_error() -> None:
    obs = [
        PriceObservation(obs_date=date(2025, 1, 1), price=100.0),
        PriceObservation(obs_date=date(2025, 1, 8), price=102.0),
    ]
    with pytest.raises(ValueError, match="Historique insuffisant"):
        compute_regression(obs)

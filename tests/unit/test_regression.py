"""Exhaustive unit tests for the Hiboo-aligned regression engine."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from backend.regression import (
    PriceObservation,
    classify_valuation,
    classify_volatility,
    compute_regression,
    evaluate_stability,
)

pytestmark = pytest.mark.unit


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
    metrics, series = compute_regression(obs, mode="log", horizon="10y", requested_years=10)

    assert metrics.cagr_pct == pytest.approx(12.0, abs=0.02)
    assert metrics.point_to_point_cagr_pct == pytest.approx(12.0, abs=0.02)
    assert metrics.r_squared == pytest.approx(1.0, abs=1e-4)
    assert metrics.sigma == pytest.approx(0.0, abs=1e-4)
    assert metrics.hiboo_volatility_pct == pytest.approx(0.0, abs=0.1)
    assert metrics.deviation_pct == pytest.approx(0.0, abs=0.05)
    assert metrics.z_score == pytest.approx(0.0, abs=0.01)
    assert metrics.valuation_code == "normal"
    assert len(series) == len(obs)


def test_log_regression_hiboo_volatility_and_band_symmetry() -> None:
    obs = _make_exponential_series(years=20, annual_growth=0.08, start_price=40.0)
    perturbed = [
        PriceObservation(
            obs_date=item.obs_date,
            price=item.price * math.exp(0.18 * math.sin(i * 0.25)),
        )
        for i, item in enumerate(obs)
    ]

    metrics, series = compute_regression(perturbed, mode="log", horizon="20y", requested_years=20)

    assert metrics.cagr_pct == pytest.approx(8.0, abs=0.5)
    assert 0.85 < metrics.r_squared < 1.0
    assert metrics.hiboo_volatility_pct == pytest.approx((math.exp(metrics.sigma) - 1.0) * 100.0, abs=0.15)
    assert metrics.volatility_level == "calm"

    for pt in series:
        assert pt.upper_2s > pt.upper_1s > pt.regression > pt.lower_1s > pt.lower_2s
        ratio_up = pt.upper_1s / pt.regression
        ratio_down = pt.regression / pt.lower_1s
        assert ratio_up == pytest.approx(ratio_down, rel=1e-2)


def test_unsorted_and_invalid_prices_are_filtered_and_sorted() -> None:
    obs = _make_exponential_series(years=5, annual_growth=0.10, start_price=25.0, step_days=30)
    dirty = list(reversed(obs)) + [
        PriceObservation(obs_date=date(2018, 6, 1), price=-10.0),
        PriceObservation(obs_date=date(2018, 7, 1), price=0.0),
        PriceObservation(obs_date=date(2018, 8, 1), price=float("nan")),
        PriceObservation(obs_date=date(2018, 9, 1), price=float("inf")),
    ]

    metrics, series = compute_regression(dirty, mode="log", horizon="5y", requested_years=5)
    assert metrics.observations == len(obs)
    assert metrics.cagr_pct == pytest.approx(10.0, abs=0.05)
    assert [pt.date for pt in series] == sorted(pt.date for pt in series)


def test_ddof_parameter_changes_residual_sigma_predictably() -> None:
    obs = [
        PriceObservation(obs_date=date(2020, 1, 1) + timedelta(days=i * 30), price=100.0 * (1.05 if i % 2 else 0.95))
        for i in range(12)
    ]
    m0, _ = compute_regression(obs, mode="log", ddof=0)
    m2, _ = compute_regression(obs, mode="log", ddof=2)
    assert m2.sigma > m0.sigma


def test_linear_regression_recovers_exact_slope() -> None:
    start = date(2016, 1, 1)
    obs = [
        PriceObservation(obs_date=start + timedelta(days=i * 30), price=100.0 + 15.0 * (i * 30 / 365.25))
        for i in range(120)
    ]
    metrics, _ = compute_regression(obs, mode="linear", horizon="10y", requested_years=10)

    assert metrics.slope == pytest.approx(15.0, abs=0.05)
    assert metrics.r_squared == pytest.approx(1.0, abs=1e-4)
    assert metrics.sigma == pytest.approx(0.0, abs=1e-4)


@pytest.mark.parametrize(
    ("z_score", "expected_code"),
    [
        (-2.5, "manifest_opportunity"),
        (-2.0, "manifest_opportunity"),
        (-1.99, "discount"),
        (-1.0, "discount"),
        (-0.99, "normal"),
        (0.0, "normal"),
        (0.99, "normal"),
        (1.0, "overvalued"),
        (1.99, "overvalued"),
        (2.0, "manifest_overvalued"),
        (3.1, "manifest_overvalued"),
    ],
)
def test_classify_valuation_exact_hiboo_boundaries(z_score: float, expected_code: str) -> None:
    code, label, prob = classify_valuation(z_score)
    assert code == expected_code
    assert label
    assert prob


@pytest.mark.parametrize(
    ("vol_pct", "expected_level"),
    [
        (None, "moderate"),
        (10.3, "calm"),
        (19.9, "calm"),
        (20.0, "moderate"),
        (28.5, "moderate"),
        (35.0, "moderate"),
        (35.1, "high"),
        (104.0, "high"),
    ],
)
def test_classify_volatility_against_market_benchmark(
    vol_pct: float | None, expected_level: str
) -> None:
    level, label = classify_volatility(vol_pct)
    assert level == expected_level
    assert label


def test_evaluate_stability_all_states() -> None:
    assert evaluate_stability(11.0, 11.8, True).status == "stable"
    assert evaluate_stability(16.0, 10.0, True).status == "accelerating"
    assert evaluate_stability(6.0, 11.0, True).status == "slowing"
    assert evaluate_stability(-9.8, 14.5, True).status == "divergent"
    assert evaluate_stability(12.0, None, False).status == "insufficient"


def test_insufficient_or_zero_span_observations_raise() -> None:
    with pytest.raises(ValueError, match="Historique insuffisant"):
        compute_regression(
            [
                PriceObservation(obs_date=date(2025, 1, 1), price=100.0),
                PriceObservation(obs_date=date(2025, 1, 8), price=102.0),
            ]
        )

    with pytest.raises(ValueError, match="strictement positive"):
        compute_regression(
            [
                PriceObservation(obs_date=date(2025, 1, 1), price=100.0),
                PriceObservation(obs_date=date(2025, 1, 1), price=101.0),
                PriceObservation(obs_date=date(2025, 1, 1), price=102.0),
            ]
        )

"""Mathematical engine for Hiboo-style long-term stock regression analysis.

Default model ("log"):
    Fits an Ordinary Least Squares (OLS) linear regression on log-prices
    y_i = ln(P_i) against exact elapsed time in years t_i = (d_i - d_0) / 365.25.

    Fitted curve:
        P_hat(t) = exp(alpha + beta * t)

    Annualized trend growth (CAGR):
        CAGR = exp(beta) - 1

    Log-residuals & standard deviation:
        r_i = ln(P_i) - (alpha + beta * t_i)
        sigma = sqrt(sum(r_i^2) / (N - ddof))

    Channel bands (+/- 1 sigma, +/- 2 sigma):
        P_hat_{+k*sigma}(t) = P_hat(t) * exp(+k * sigma)
        P_hat_{-k*sigma}(t) = P_hat(t) * exp(-k * sigma)

    On a logarithmic price axis, the central line and all +/- k*sigma bands
    appear as exact parallel straight lines.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np

from backend.models import (
    IntervalType,
    PriceType,
    RegressionMetrics,
    RegressionMode,
    RegressionPoint,
    ValuationCode,
)

DAYS_PER_YEAR = 365.25


@dataclass(frozen=True)
class PriceObservation:
    obs_date: date
    price: float


def classify_valuation(z_score: float) -> tuple[ValuationCode, str]:
    """Map a z-score (in standard deviations from the regression line) to a readable zone."""
    if z_score <= -1.5:
        return "deep_discount", "Forte décote (< −1,5 σ)"
    if z_score <= -0.75:
        return "discount", "Zone de décote (−1,5 σ à −0,75 σ)"
    if z_score < 0.75:
        return "fair", "Proche de la droite centrale"
    if z_score < 1.5:
        return "premium", "Zone de surcote (+0,75 σ à +1,5 σ)"
    return "deep_premium", "Forte surcote (> +1,5 σ)"


def compute_regression(
    observations: list[PriceObservation],
    *,
    mode: RegressionMode = "log",
    price_type: PriceType = "close",
    interval: IntervalType = "1wk",
    requested_years: int | None = 10,
    ddof: int = 2,
) -> tuple[RegressionMetrics, list[RegressionPoint]]:
    """Compute long-term OLS regression and +/- 1s, +/- 2s standard deviation channels.

    Args:
        observations: Chronologically ordered price observations.
        mode: "log" (Hiboo-style exponential / log-linear) or "linear" (arithmetic OLS).
        price_type: Label recorded in metadata ("close" or "adj_close").
        interval: Sampling frequency label ("1d", "1wk", "1mo").
        requested_years: Requested horizon in years (or None for full history).
        ddof: Degrees of freedom adjustment for residual standard deviation (0, 1, or 2).

    Returns:
        Tuple of (RegressionMetrics, list[RegressionPoint]).

    Raises:
        ValueError: If fewer than 3 valid positive observations exist.
    """
    valid = [obs for obs in observations if math.isfinite(obs.price) and obs.price > 0]
    valid.sort(key=lambda obs: obs.obs_date)

    if len(valid) < 3:
        raise ValueError(
            f"Historique insuffisant pour calculer une régression ({len(valid)} points valides)."
        )

    dates = [obs.obs_date for obs in valid]
    prices = np.array([obs.price for obs in valid], dtype=np.float64)

    origin = dates[0]
    t = np.array([(d - origin).days / DAYS_PER_YEAR for d in dates], dtype=np.float64)
    actual_years = float(t[-1])

    if actual_years <= 0:
        raise ValueError("La période temporelle des observations doit être strictement positive.")

    n = len(valid)
    effective_ddof = min(max(ddof, 0), n - 1)
    if n <= 2:
        effective_ddof = 0

    t_mean = float(np.mean(t))
    t_centered = t - t_mean
    sxx = float(np.dot(t_centered, t_centered))
    if sxx <= 0:
        raise ValueError("Variance temporelle nulle impossible pour la régression.")

    if mode == "log":
        y = np.log(prices)
        y_mean = float(np.mean(y))
        slope = float(np.dot(t_centered, y - y_mean) / sxx)
        intercept = y_mean - slope * t_mean
        y_hat = intercept + slope * t
        residuals = y - y_hat

        ss_res = float(np.dot(residuals, residuals))
        ss_tot = float(np.dot(y - y_mean, y - y_mean))
        r_squared = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 1.0
        r_squared = max(0.0, min(1.0, r_squared))

        sigma = math.sqrt(ss_res / (n - effective_ddof)) if n > effective_ddof else 0.0
        if sigma <= 1e-12:
            sigma = 0.0

        reg_prices = np.exp(y_hat)
        upper_1s = np.exp(y_hat + sigma)
        lower_1s = np.exp(y_hat - sigma)
        upper_2s = np.exp(y_hat + 2.0 * sigma)
        lower_2s = np.exp(y_hat - 2.0 * sigma)

        z_scores = residuals / sigma if sigma > 0 else np.zeros_like(residuals)
        deviations_pct = (prices / reg_prices - 1.0) * 100.0

        cagr_pct: float | None = (math.exp(slope) - 1.0) * 100.0
        band_1s_up_pct: float | None = (math.exp(sigma) - 1.0) * 100.0
        band_1s_down_pct: float | None = (math.exp(-sigma) - 1.0) * 100.0
    else:
        y = prices
        y_mean = float(np.mean(y))
        slope = float(np.dot(t_centered, y - y_mean) / sxx)
        intercept = y_mean - slope * t_mean
        y_hat = intercept + slope * t
        residuals = y - y_hat

        ss_res = float(np.dot(residuals, residuals))
        ss_tot = float(np.dot(y - y_mean, y - y_mean))
        r_squared = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 1.0
        r_squared = max(0.0, min(1.0, r_squared))

        sigma = math.sqrt(ss_res / (n - effective_ddof)) if n > effective_ddof else 0.0
        if sigma <= 1e-12:
            sigma = 0.0

        reg_prices = y_hat
        upper_1s = y_hat + sigma
        lower_1s = y_hat - sigma
        upper_2s = y_hat + 2.0 * sigma
        lower_2s = y_hat - 2.0 * sigma

        z_scores = residuals / sigma if sigma > 0 else np.zeros_like(residuals)
        with np.errstate(divide="ignore", invalid="ignore"):
            deviations_pct = np.where(
                reg_prices != 0, (prices / reg_prices - 1.0) * 100.0, 0.0
            )

        if reg_prices[0] > 0 and reg_prices[-1] > 0 and actual_years > 0:
            cagr_pct = ((float(reg_prices[-1]) / float(reg_prices[0])) ** (1.0 / actual_years) - 1.0) * 100.0
        else:
            cagr_pct = None
        band_1s_up_pct = (sigma / float(reg_prices[-1]) * 100.0) if reg_prices[-1] > 0 else None
        band_1s_down_pct = -band_1s_up_pct if band_1s_up_pct is not None else None

    current_price = float(prices[-1])
    start_price = float(prices[0])
    theoretical_price = float(reg_prices[-1])
    latest_z = float(z_scores[-1])
    latest_dev = float(deviations_pct[-1])
    total_return_pct = (current_price / start_price - 1.0) * 100.0
    valuation_code, valuation_label = classify_valuation(latest_z)

    series = [
        RegressionPoint(
            date=dates[i].isoformat(),
            price=round(float(prices[i]), 4),
            regression=round(float(reg_prices[i]), 4),
            upper_1s=round(float(upper_1s[i]), 4),
            lower_1s=round(float(lower_1s[i]), 4),
            upper_2s=round(float(upper_2s[i]), 4),
            lower_2s=round(float(lower_2s[i]), 4),
            z_score=round(float(z_scores[i]), 3),
            deviation_pct=round(float(deviations_pct[i]), 2),
        )
        for i in range(n)
    ]

    metrics = RegressionMetrics(
        mode=mode,
        price_type=price_type,
        interval=interval,
        requested_years=requested_years,
        actual_years=round(actual_years, 2),
        observations=n,
        start_date=dates[0].isoformat(),
        end_date=dates[-1].isoformat(),
        start_price=round(start_price, 4),
        current_price=round(current_price, 4),
        theoretical_price=round(theoretical_price, 4),
        cagr_pct=round(cagr_pct, 2) if cagr_pct is not None else None,
        total_return_pct=round(total_return_pct, 2),
        r_squared=round(r_squared, 4),
        sigma=round(sigma, 4),
        band_1s_up_pct=round(band_1s_up_pct, 2) if band_1s_up_pct is not None else None,
        band_1s_down_pct=round(band_1s_down_pct, 2) if band_1s_down_pct is not None else None,
        deviation_pct=round(latest_dev, 2),
        z_score=round(latest_z, 2),
        valuation_code=valuation_code,
        valuation_label=valuation_label,
        slope=round(slope, 6),
        intercept=round(intercept, 6),
        ddof=effective_ddof,
    )

    return metrics, series

"""Mathematical engine for the Hiboo long-term stock regression method.

Grounded in the two official Hiboo methodological videos (Marie de Raismes & Guillaume Rouvier):
- Log-normal price model: OLS linear regression on y_i = ln(P_i) against exact elapsed
  years t_i = (d_i - d_0) / 365.25, rendered on a logarithmic price scale.
- Central trend line: P_hat(t) = exp(alpha + beta * t)
- Annualized slope (CAGR): exp(beta) - 1
- Residual standard deviation: sigma = sqrt(sum((ln(P_i) - y_hat_i)^2) / (N - ddof))
- Hiboo volatility ("taille de l'écart-type"): (exp(sigma) - 1) * 100
  (calibrated against Hiboo examples: Air Liquide ~10%, L'Oréal ~15-19%, market average ~28-30%,
   OPmobility ~100%).
- Exact normal bell-curve channels (+/- 1 sigma: ~68%, +/- 2 sigma: ~95%, tails ~2.5% each):
  P_hat_{+k*sigma}(t) = P_hat(t) * exp(+k * sigma)
  P_hat_{-k*sigma}(t) = P_hat(t) * exp(-k * sigma)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np

from backend.models import (
    HorizonType,
    IntervalType,
    PriceType,
    RegressionMetrics,
    RegressionMode,
    RegressionPoint,
    StabilityCheck,
    ValuationCode,
    VolatilityLevel,
)

DAYS_PER_YEAR = 365.25


@dataclass(frozen=True)
class PriceObservation:
    obs_date: date
    price: float


def classify_valuation(z_score: float) -> tuple[ValuationCode, str, str]:
    """Map a z-score to the exact 5 Hiboo log-normal bell-curve zones & probabilities."""
    if z_score <= -2.0:
        return (
            "manifest_opportunity",
            "Opportunité manifeste (< −2 σ)",
            "~2,5 % du temps (1 fois sur 40)",
        )
    if z_score <= -1.0:
        return (
            "discount",
            "En solde / Décote (−2 σ à −1 σ)",
            "~13,5 % du temps",
        )
    if z_score < 1.0:
        return (
            "normal",
            "Zone normale (−1 σ à +1 σ)",
            "~68 % du temps (2 fois sur 3)",
        )
    if z_score < 2.0:
        return (
            "overvalued",
            "Cher / Surévalué (+1 σ à +2 σ)",
            "~13,5 % du temps",
        )
    return (
        "manifest_overvalued",
        "Surévalué manifeste (> +2 σ)",
        "~2,5 % du temps (1 fois sur 40)",
    )


def classify_volatility(hiboo_vol_pct: float | None) -> tuple[VolatilityLevel, str]:
    """Classify Hiboo channel width (1 sigma in %) relative to the ~28-30% market average."""
    if hiboo_vol_pct is None:
        return "moderate", "Non applicable"
    if hiboo_vol_pct < 20.0:
        return "calm", "Calme (< moyenne marché ~28 %)"
    if hiboo_vol_pct <= 35.0:
        return "moderate", "Proche de la moyenne marché (~28–30 %)"
    return "high", "Nerveuse / Cyclique (> moyenne marché)"


def evaluate_stability(
    cagr_10y: float | None,
    cagr_20y: float | None,
    has_20y_history: bool,
) -> StabilityCheck:
    """Implement Guillaume Rouvier's 10Y vs 20Y slope stability test.

    On 20Y, PER valuation shifts are diluted across cycles; comparing 10Y vs 20Y reveals
    whether the underlying earnings growth trajectory stayed consistent or underwent a
    structural shift / PER re-rating.
    """
    if not has_20y_history or cagr_10y is None or cagr_20y is None:
        return StabilityCheck(
            status="insufficient",
            title="Historique < 20 ans",
            detail=(
                "Hiboo recommande au minimum 20 ans d'historique pour diluer les variations de PER "
                "et traverser plusieurs cycles complets avant de prolonger la droite."
            ),
            cagr_10y_pct=cagr_10y,
            cagr_20y_pct=cagr_20y,
            delta_pp=None,
            has_20y_history=has_20y_history,
        )

    delta = round(cagr_10y - cagr_20y, 2)

    # Opposite sign (e.g. positive over 20Y but negative over 10Y)
    if (cagr_20y > 2.0 and cagr_10y < 0.0) or (cagr_20y < -2.0 and cagr_10y > 2.0):
        return StabilityCheck(
            status="divergent",
            title="Inflexion structurelle entre 20 ans et 10 ans",
            detail=(
                f"La pente change de direction entre 20 ans ({cagr_20y:+.1f} %/an) et 10 ans "
                f"({cagr_10y:+.1f} %/an). Selon Hiboo, vérifiez dans les comptes s'il y a une "
                "rupture durable du modèle économique ou une compression/expansion de PER."
            ),
            cagr_10y_pct=cagr_10y,
            cagr_20y_pct=cagr_20y,
            delta_pp=delta,
            has_20y_history=True,
        )

    if abs(delta) <= 2.5:
        return StabilityCheck(
            status="stable",
            title="Pente stable entre 10 ans et 20 ans",
            detail=(
                f"Écart limité ({delta:+.1f} pts/an) entre 10 ans ({cagr_10y:+.1f} %/an) et 20 ans "
                f"({cagr_20y:+.1f} %/an) : la trajectoire de fond est cohérente dans la durée. "
                "La droite à 20 ans constitue un bon repère de croissance long terme."
            ),
            cagr_10y_pct=cagr_10y,
            cagr_20y_pct=cagr_20y,
            delta_pp=delta,
            has_20y_history=True,
        )

    if delta > 2.5:
        return StabilityCheck(
            status="accelerating",
            title="Accélération sur 10 ans (attention à l'effet PER)",
            detail=(
                f"La pente à 10 ans ({cagr_10y:+.1f} %/an) dépasse nettement celle à 20 ans "
                f"({cagr_20y:+.1f} %/an, {delta:+.1f} pts). Vérifiez si cette accélération vient "
                "d'une vraie hausse des bénéfices ou d'un re-rating (gonflement du PER) non reproductible."
            ),
            cagr_10y_pct=cagr_10y,
            cagr_20y_pct=cagr_20y,
            delta_pp=delta,
            has_20y_history=True,
        )

    return StabilityCheck(
        status="slowing",
        title="Ralentissement sur les 10 dernières années",
        detail=(
            f"La pente à 10 ans ({cagr_10y:+.1f} %/an) est inférieure de {abs(delta):.1f} pts à "
            f"la pente à 20 ans ({cagr_20y:+.1f} %/an). Vérifiez si la croissance des bénéfices "
            "ralentit ou si le marché a comprimé le PER par méfiance."
        ),
        cagr_10y_pct=cagr_10y,
        cagr_20y_pct=cagr_20y,
        delta_pp=delta,
        has_20y_history=True,
    )


def compute_regression(
    observations: list[PriceObservation],
    *,
    mode: RegressionMode = "log",
    price_type: PriceType = "adj_close",
    interval: IntervalType = "1wk",
    horizon: HorizonType = "20y",
    requested_years: int | None = 20,
    min_available_date: str | None = None,
    max_available_date: str | None = None,
    ddof: int = 2,
) -> tuple[RegressionMetrics, list[RegressionPoint]]:
    """Compute Hiboo-style log-linear (or arithmetic linear) OLS regression and +/-1s, +/-2s bands."""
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
        hiboo_volatility_pct: float | None = band_1s_up_pct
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
            cagr_pct = (
                (float(reg_prices[-1]) / float(reg_prices[0])) ** (1.0 / actual_years) - 1.0
            ) * 100.0
        else:
            cagr_pct = None
        band_1s_up_pct = (sigma / float(reg_prices[-1]) * 100.0) if reg_prices[-1] > 0 else None
        band_1s_down_pct = -band_1s_up_pct if band_1s_up_pct is not None else None
        hiboo_volatility_pct = band_1s_up_pct

    current_price = float(prices[-1])
    start_price = float(prices[0])
    theoretical_price = float(reg_prices[-1])
    latest_z = float(z_scores[-1])
    latest_dev = float(deviations_pct[-1])
    total_return_pct = (current_price / start_price - 1.0) * 100.0
    point_to_point_cagr_pct = (
        ((current_price / start_price) ** (1.0 / actual_years) - 1.0) * 100.0
        if start_price > 0 and current_price > 0 and actual_years >= 0.25
        else None
    )

    valuation_code, valuation_label, valuation_probability = classify_valuation(latest_z)
    vol_level, vol_label = classify_volatility(hiboo_volatility_pct)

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
        horizon=horizon,
        requested_years=requested_years,
        actual_years=round(actual_years, 2),
        observations=n,
        start_date=dates[0].isoformat(),
        end_date=dates[-1].isoformat(),
        min_available_date=min_available_date or dates[0].isoformat(),
        max_available_date=max_available_date or dates[-1].isoformat(),
        start_price=round(start_price, 4),
        current_price=round(current_price, 4),
        theoretical_price=round(theoretical_price, 4),
        cagr_pct=round(cagr_pct, 2) if cagr_pct is not None else None,
        point_to_point_cagr_pct=(
            round(point_to_point_cagr_pct, 2) if point_to_point_cagr_pct is not None else None
        ),
        total_return_pct=round(total_return_pct, 2),
        r_squared=round(r_squared, 4),
        sigma=round(sigma, 4),
        hiboo_volatility_pct=(
            round(hiboo_volatility_pct, 1) if hiboo_volatility_pct is not None else None
        ),
        volatility_level=vol_level,
        volatility_label=vol_label,
        band_1s_up_pct=round(band_1s_up_pct, 1) if band_1s_up_pct is not None else None,
        band_1s_down_pct=round(band_1s_down_pct, 1) if band_1s_down_pct is not None else None,
        deviation_pct=round(latest_dev, 2),
        z_score=round(latest_z, 2),
        valuation_code=valuation_code,
        valuation_label=valuation_label,
        valuation_probability=valuation_probability,
        slope=round(slope, 6),
        intercept=round(intercept, 6),
        ddof=effective_ddof,
    )

    return metrics, series

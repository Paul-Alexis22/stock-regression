"""FastAPI application serving the Hiboo-style stock regression API and static frontend."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.market_data import POPULAR_STOCKS, MarketDataError, MarketDataService
from backend.models import (
    HorizonComparison,
    HorizonType,
    IntervalType,
    PriceType,
    RegressionMode,
    StockRegressionResponse,
    StockSearchResponse,
)
from backend.regression import PriceObservation, compute_regression, evaluate_stability
from backend.security import (
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    parse_bool_env,
    parse_cors_origins,
)

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

ENABLE_DOCS = parse_bool_env("ENABLE_DOCS", default=True)
ENABLE_HSTS = parse_bool_env("ENABLE_HSTS", default=False)
TRUST_PROXY_HEADERS = parse_bool_env("TRUST_PROXY_HEADERS", default=False)
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))

app = FastAPI(
    title="Stock Regression — Méthode Hiboo (10 ans / 20 ans)",
    description=(
        "API et interface web de calcul de droite de régression log-normale long terme "
        "(10 ans, 20 ans, depuis 2003, depuis 1992 ou période libre) fidèle à la méthodologie Hiboo."
    ),
    version="0.2.0",
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url="/redoc" if ENABLE_DOCS else None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
)

rate_limiter = SlidingWindowRateLimiter(
    max_requests=RATE_LIMIT_PER_MINUTE,
    window_seconds=60,
)

cors_origins = parse_cors_origins()
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_methods=["GET"],
        allow_headers=["Accept", "Content-Type"],
    )

app.add_middleware(
    RateLimitMiddleware,
    limiter=rate_limiter,
    trust_proxy_headers=TRUST_PROXY_HEADERS,
)
app.add_middleware(
    SecurityHeadersMiddleware,
    enable_hsts=ENABLE_HSTS,
    trust_proxy_headers=TRUST_PROXY_HEADERS,
)

market_service = MarketDataService()

HIBOO_2003_DATE = date(2003, 1, 1)
HIBOO_1992_DATE = date(1992, 1, 1)


def _slice_for_horizon(
    full_series: list[PriceObservation],
    horizon: HorizonType,
    start_date: date | None,
    end_date: date | None,
) -> tuple[list[PriceObservation], int | None]:
    if horizon == "custom":
        if start_date and end_date and start_date >= end_date:
            raise HTTPException(
                status_code=422,
                detail="La date de début doit être antérieure à la date de fin.",
            )
        sliced = market_service.slice_date_range(full_series, start_date, end_date)
        return sliced, None
    if horizon == "5y":
        return market_service.slice_years(full_series, 5), 5
    if horizon == "10y":
        return market_service.slice_years(full_series, 10), 10
    if horizon == "20y":
        return market_service.slice_years(full_series, 20), 20
    if horizon == "since_2003":
        sliced = market_service.slice_date_range(full_series, HIBOO_2003_DATE, None)
        return (sliced if len(sliced) >= 3 else list(full_series)), None
    if horizon == "since_1992":
        sliced = market_service.slice_date_range(full_series, HIBOO_1992_DATE, None)
        return (sliced if len(sliced) >= 3 else list(full_series)), None
    return list(full_series), None


def build_methodology_notes(
    mode: RegressionMode,
    price_type: PriceType,
    interval: IntervalType,
    ddof: int,
) -> list[str]:
    """Return transparent French notes aligned with the two Hiboo reference videos."""
    mode_note = (
        "Loi log-normale (méthode Hiboo) : régression OLS sur ln(Cours) vs temps exact en années, "
        "pente annuelle CAGR = exp(β) − 1, volatilité Hiboo = exp(σ) − 1 et canaux multiplicatifs "
        "±1σ (~68 % du temps) et ±2σ (~95 % du temps, queues à ~2,5 % chacune)."
        if mode == "log"
        else "Mode comparaison : régression linéaire arithmétique (moindres carrés ordinaires sur le cours brut) "
        "avec bandes additives ±1σ / ±2σ."
    )
    price_note = (
        "Cours dividendes réinvestis (Adj Close / rendement total) — choix par défaut recommandé par Hiboo "
        "afin de ne pas pénaliser les sociétés à fort dividende sur 10 à 20 ans."
        if price_type == "adj_close"
        else "Cours hors dividendes (Close ajusté des splits uniquement) — utile pour isoler l'évolution du cours nu."
    )
    interval_labels = {
        "1d": "journalier (1d)",
        "1wk": "hebdomadaire (1wk)",
        "1mo": "mensuel (1mo)",
    }
    return [
        mode_note,
        price_note,
        f"Échantillonnage : {interval_labels[interval]}, écart-type des résidus calculé avec ddof={ddof} (N − {ddof}).",
        "Repères temporels Hiboo : ≥ 20 ans (ou depuis 2003, après la bulle internet et l'entrée de la Chine à l'OMC) pour les actions ; depuis 1992 pour les indices.",
        "Règle d'or Hiboo : « La droite donne le cadre, les comptes la valident » (vérifier durée ≥ 20 ans, absence d'effet PER artificiel et absence de rupture de modèle économique).",
    ]


@app.get("/api/health")
def healthcheck() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/stocks/popular", response_model=StockSearchResponse)
def get_popular_stocks() -> StockSearchResponse:
    return StockSearchResponse(query="", results=POPULAR_STOCKS)


@app.get("/api/stocks/search", response_model=StockSearchResponse)
def search_stocks(
    q: str = Query("", max_length=60, description="Nom d'entreprise ou symbole boursier"),
    limit: int = Query(12, ge=1, le=25),
) -> StockSearchResponse:
    results = market_service.search(q, limit=limit)
    return StockSearchResponse(query=q, results=results)


@app.get("/api/stocks/{symbol}/regression", response_model=StockRegressionResponse)
def get_stock_regression(
    symbol: str,
    horizon: HorizonType = Query(
        "20y",
        description="Horizon : '10y', '20y' (défaut Hiboo), 'since_2003', 'since_1992', '5y', 'max', ou 'custom'",
    ),
    start_date: date | None = Query(
        None, description="Date de début personnalisée (YYYY-MM-DD, utilisé avec horizon=custom)"
    ),
    end_date: date | None = Query(
        None, description="Date de fin personnalisée (YYYY-MM-DD, utilisé avec horizon=custom)"
    ),
    mode: RegressionMode = Query(
        "log", description="Modèle : 'log' (loi log-normale Hiboo) ou 'linear'"
    ),
    price_type: PriceType = Query(
        "adj_close",
        description="'adj_close' (dividendes réinvestis, défaut Hiboo) ou 'close' (hors dividendes)",
    ),
    interval: IntervalType = Query(
        "1wk", description="Fréquence d'échantillonnage : '1d', '1wk' ou '1mo'"
    ),
    ddof: int = Query(2, ge=0, le=2, description="Degrés de liberté pour l'écart-type des résidus"),
) -> StockRegressionResponse:
    try:
        history = market_service.get_history(symbol, interval=interval)
    except MarketDataError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    full_series = market_service.select_price_series(history, price_type)
    min_avail = full_series[0].obs_date.isoformat()
    max_avail = full_series[-1].obs_date.isoformat()

    sliced, requested_years = _slice_for_horizon(full_series, horizon, start_date, end_date)

    try:
        metrics, series = compute_regression(
            sliced,
            mode=mode,
            price_type=price_type,
            interval=interval,
            horizon=horizon,
            requested_years=requested_years,
            min_available_date=min_avail,
            max_available_date=max_avail,
            ddof=ddof,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Compute multi-horizon comparisons (10 ans, 20 ans, Depuis 2003, Depuis 1992)
    comparisons: list[HorizonComparison] = []
    full_span_years = (
        (full_series[-1].obs_date - full_series[0].obs_date).days / 365.25
        if len(full_series) >= 2
        else 0.0
    )

    cagr_10y: float | None = None
    cagr_20y: float | None = None
    has_20y_history = full_span_years >= 18.0

    comparison_specs: list[tuple[HorizonType, str, list[PriceObservation], int | None, bool]] = [
        (
            "10y",
            "10 ans",
            market_service.slice_years(full_series, 10),
            10,
            full_span_years >= 7.5,
        ),
        (
            "20y",
            "20 ans",
            market_service.slice_years(full_series, 20),
            20,
            full_span_years >= 15.0,
        ),
        (
            "since_2003",
            "Depuis 2003 (Hiboo)",
            market_service.slice_date_range(full_series, HIBOO_2003_DATE, None),
            None,
            full_series[0].obs_date <= date(2005, 1, 1),
        ),
        (
            "since_1992",
            "Depuis 1992 (Indices)",
            market_service.slice_date_range(full_series, HIBOO_1992_DATE, None),
            None,
            full_series[0].obs_date <= date(1995, 1, 1),
        ),
    ]

    for cmp_key, cmp_label, cmp_slice, cmp_req_years, eligible in comparison_specs:
        if not eligible or len(cmp_slice) < 3:
            continue
        try:
            cmp_metrics, _ = compute_regression(
                cmp_slice,
                mode=mode,
                price_type=price_type,
                interval=interval,
                horizon=cmp_key,
                requested_years=cmp_req_years,
                min_available_date=min_avail,
                max_available_date=max_avail,
                ddof=ddof,
            )
        except ValueError:
            continue

        if cmp_key == "10y":
            cagr_10y = cmp_metrics.cagr_pct
        elif cmp_key == "20y":
            cagr_20y = cmp_metrics.cagr_pct

        comparisons.append(
            HorizonComparison(
                horizon_key=cmp_key,
                label=cmp_label,
                actual_years=cmp_metrics.actual_years,
                cagr_pct=cmp_metrics.cagr_pct,
                hiboo_volatility_pct=cmp_metrics.hiboo_volatility_pct,
                r_squared=cmp_metrics.r_squared,
                z_score=cmp_metrics.z_score,
                deviation_pct=cmp_metrics.deviation_pct,
                theoretical_price=cmp_metrics.theoretical_price,
                valuation_code=cmp_metrics.valuation_code,
                valuation_label=cmp_metrics.valuation_label,
            )
        )

    stability = evaluate_stability(
        cagr_10y=cagr_10y,
        cagr_20y=cagr_20y,
        has_20y_history=has_20y_history,
    )

    return StockRegressionResponse(
        symbol=history.symbol,
        name=history.name,
        exchange=history.exchange,
        currency=history.currency,
        metrics=metrics,
        stability=stability,
        comparisons=comparisons,
        series=series,
        methodology_notes=build_methodology_notes(mode, price_type, interval, ddof),
    )


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")

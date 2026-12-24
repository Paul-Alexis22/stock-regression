"""FastAPI application serving the stock regression API and static frontend."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.market_data import MarketDataError, MarketDataService, POPULAR_STOCKS
from backend.models import (
    HorizonComparison,
    IntervalType,
    PriceType,
    RegressionMode,
    StockRegressionResponse,
    StockSearchResponse,
)
from backend.regression import compute_regression

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(
    title="Stock Regression — Analyse de droite de régression long terme",
    description=(
        "API et interface web de calcul de droite de régression long terme "
        "(10 ans / 20 ans) inspirée de la méthode Hiboo."
    ),
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

market_service = MarketDataService()

HORIZON_MAP: dict[str, int | None] = {
    "5y": 5,
    "10y": 10,
    "15y": 15,
    "20y": 20,
    "max": None,
}


def build_methodology_notes(
    mode: RegressionMode,
    price_type: PriceType,
    interval: IntervalType,
    ddof: int,
) -> list[str]:
    """Return transparent French notes documenting exact calculation choices for discussion."""
    mode_note = (
        "Régression log-linéaire (moindres carrés ordinaires sur ln(Cours) vs temps en années exactes) : "
        "la pente donne directement le CAGR = exp(β) − 1 et les canaux ±1σ / ±2σ sont multiplicatifs exp(±k·σ)."
        if mode == "log"
        else "Régression linéaire arithmétique (moindres carrés ordinaires sur Cours vs temps en années) "
        "avec bandes additives ±1σ / ±2σ."
    )
    price_note = (
        "Série utilisée : Cours ajusté des splits et dividendes (Adj Close / rendement total)."
        if price_type == "adj_close"
        else "Série utilisée : Cours de clôture ajusté des splits uniquement (Close, hors réinvestissement des dividendes)."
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
        "Paramètres ouverts à ajustement après discussion sur la méthodologie exacte Hiboo (dividendes, pas temporel, pondération, ddof).",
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
    horizon: Literal["5y", "10y", "15y", "20y", "max"] = Query(
        "10y", description="Horizon d'analyse (10y et 20y principaux, ou 5y, 15y, max)"
    ),
    mode: RegressionMode = Query(
        "log", description="Type de régression : 'log' (style Hiboo) ou 'linear'"
    ),
    price_type: PriceType = Query(
        "close", description="'close' (ajusté splits) ou 'adj_close' (splits + dividendes)"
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
    requested_years = HORIZON_MAP[horizon]
    sliced = market_service.slice_years(full_series, requested_years)

    try:
        metrics, series = compute_regression(
            sliced,
            mode=mode,
            price_type=price_type,
            interval=interval,
            requested_years=requested_years,
            ddof=ddof,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Always compute 10Y vs 20Y (and 5Y if available) comparisons from the same cached series
    comparisons: list[HorizonComparison] = []
    full_span_years = (
        (full_series[-1].obs_date - full_series[0].obs_date).days / 365.25
        if len(full_series) >= 2
        else 0.0
    )
    for cmp_years in (5, 10, 20):
        # Include a comparison window if we have at least 75% of the requested span
        if full_span_years < cmp_years * 0.75:
            continue
        cmp_slice = market_service.slice_years(full_series, cmp_years)
        try:
            cmp_metrics, _ = compute_regression(
                cmp_slice,
                mode=mode,
                price_type=price_type,
                interval=interval,
                requested_years=cmp_years,
                ddof=ddof,
            )
        except ValueError:
            continue
        comparisons.append(
            HorizonComparison(
                years=cmp_years,
                actual_years=cmp_metrics.actual_years,
                cagr_pct=cmp_metrics.cagr_pct,
                r_squared=cmp_metrics.r_squared,
                z_score=cmp_metrics.z_score,
                deviation_pct=cmp_metrics.deviation_pct,
                theoretical_price=cmp_metrics.theoretical_price,
                valuation_code=cmp_metrics.valuation_code,
                valuation_label=cmp_metrics.valuation_label,
            )
        )

    return StockRegressionResponse(
        symbol=history.symbol,
        name=history.name,
        exchange=history.exchange,
        currency=history.currency,
        metrics=metrics,
        comparisons=comparisons,
        series=series,
        methodology_notes=build_methodology_notes(mode, price_type, interval, ddof),
    )


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")

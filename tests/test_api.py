"""API integration tests for FastAPI routes using mocked market data."""

from __future__ import annotations

import math
from datetime import date, timedelta

from fastapi.testclient import TestClient

from backend import main
from backend.market_data import CachedHistory, MarketDataError
from backend.regression import PriceObservation

client = TestClient(main.app)


def _mock_history(symbol: str = "OR.PA") -> CachedHistory:
    start = date(1992, 1, 6)
    series: list[PriceObservation] = []
    adj_series: list[PriceObservation] = []
    for week in range(1820):  # ~35 years
        obs_date = start + timedelta(days=week * 7)
        t = (week * 7) / 365.25
        wave = math.exp(0.15 * math.sin(week * 0.12))
        close_p = 20.0 * math.exp(0.095 * t) * wave
        adj_p = 12.0 * math.exp(0.115 * t) * wave
        series.append(PriceObservation(obs_date=obs_date, price=close_p))
        adj_series.append(PriceObservation(obs_date=obs_date, price=adj_p))
    return CachedHistory(
        symbol=symbol,
        name="L'Oréal",
        exchange="Euronext Paris",
        currency="EUR",
        close_series=series,
        adj_close_series=adj_series,
        fetched_at=999999999.0,
    )


def test_health_and_index() -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    home = client.get("/")
    assert home.status_code == 200
    assert "Stock Regression" in home.text


def test_popular_stocks_endpoint() -> None:
    resp = client.get("/api/stocks/popular")
    assert resp.status_code == 200
    body = resp.json()
    symbols = [item["symbol"] for item in body["results"]]
    assert "OR.PA" in symbols
    assert "AI.PA" in symbols
    assert "AM.PA" in symbols
    assert "OPM.PA" in symbols


def test_regression_defaults_and_hiboo_horizons(monkeypatch) -> None:
    monkeypatch.setattr(main.market_service, "get_history", lambda sym, interval="1wk": _mock_history(sym))

    # Default should be 20y + adj_close (Hiboo standard)
    r_default = client.get("/api/stocks/OR.PA/regression")
    assert r_default.status_code == 200
    data = r_default.json()
    assert data["metrics"]["horizon"] == "20y"
    assert data["metrics"]["price_type"] == "adj_close"
    assert data["stability"]["status"] == "stable"
    assert [c["horizon_key"] for c in data["comparisons"]] == [
        "10y",
        "20y",
        "since_2003",
        "since_1992",
    ]

    # Compare close vs adj_close on since_2003
    r_close = client.get("/api/stocks/OR.PA/regression?horizon=since_2003&price_type=close")
    assert r_close.status_code == 200
    data_close = r_close.json()
    assert data_close["metrics"]["start_date"] >= "2003-01-01"
    assert data["metrics"]["cagr_pct"] > data_close["metrics"]["cagr_pct"]

    # Custom decade range (like Guillaume Rouvier's 2003-2012 demo)
    r_custom = client.get(
        "/api/stocks/OR.PA/regression?horizon=custom&start_date=2003-01-01&end_date=2012-12-31"
    )
    assert r_custom.status_code == 200
    data_custom = r_custom.json()
    assert data_custom["metrics"]["horizon"] == "custom"
    assert data_custom["metrics"]["start_date"].startswith("2003")
    assert data_custom["metrics"]["end_date"].startswith("2012")


def test_invalid_custom_range_returns_422(monkeypatch) -> None:
    monkeypatch.setattr(main.market_service, "get_history", lambda sym, interval="1wk": _mock_history(sym))
    resp = client.get(
        "/api/stocks/OR.PA/regression?horizon=custom&start_date=2020-01-01&end_date=2015-01-01"
    )
    assert resp.status_code == 422


def test_regression_unknown_symbol_returns_404(monkeypatch) -> None:
    def _raise(*_args, **_kwargs):
        raise MarketDataError("Symbole inconnu")

    monkeypatch.setattr(main.market_service, "get_history", _raise)
    resp = client.get("/api/stocks/INVALIDTICKER999/regression?horizon=10y")
    assert resp.status_code == 404

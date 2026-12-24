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
    start = date(2006, 1, 2)
    series: list[PriceObservation] = []
    adj_series: list[PriceObservation] = []
    for week in range(1045):
        obs_date = start + timedelta(days=week * 7)
        t = (week * 7) / 365.25
        wave = math.exp(0.15 * math.sin(week * 0.12))
        close_p = 70.0 * math.exp(0.095 * t) * wave
        adj_p = 52.0 * math.exp(0.115 * t) * wave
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
    assert "MSFT" in symbols


def test_regression_endpoint_10y_and_20y(monkeypatch) -> None:
    monkeypatch.setattr(main.market_service, "get_history", lambda sym, interval="1wk": _mock_history(sym))

    r10 = client.get("/api/stocks/OR.PA/regression?horizon=10y&mode=log")
    assert r10.status_code == 200
    data10 = r10.json()
    assert data10["symbol"] == "OR.PA"
    assert data10["currency"] == "EUR"
    assert data10["metrics"]["requested_years"] == 10
    assert 9.5 <= data10["metrics"]["actual_years"] <= 10.2
    assert len(data10["comparisons"]) == 3  # 5y, 10y, 20y
    assert [c["years"] for c in data10["comparisons"]] == [5, 10, 20]

    r20 = client.get("/api/stocks/OR.PA/regression?horizon=20y&mode=log&price_type=adj_close")
    assert r20.status_code == 200
    data20 = r20.json()
    assert data20["metrics"]["requested_years"] == 20
    assert data20["metrics"]["price_type"] == "adj_close"
    assert data20["metrics"]["cagr_pct"] > data10["metrics"]["cagr_pct"]


def test_regression_unknown_symbol_returns_404(monkeypatch) -> None:
    def _raise(*_args, **_kwargs):
        raise MarketDataError("Symbole inconnu")

    monkeypatch.setattr(main.market_service, "get_history", _raise)
    resp = client.get("/api/stocks/INVALIDTICKER999/regression?horizon=10y")
    assert resp.status_code == 404

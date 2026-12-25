"""End-to-end HTTP integration tests for the FastAPI application."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.market_data import MarketDataError
from tests.conftest import build_synthetic_history

pytestmark = pytest.mark.integration


def test_health_and_static_frontend_assets(api_client: TestClient) -> None:
    health = api_client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    home = api_client.get("/")
    assert home.status_code == 200
    assert "text/html" in home.headers["content-type"]
    assert "Stock Regression" in home.text

    for path, mime_part in [
        ("/static/css/styles.css", "text/css"),
        ("/static/js/app.js", "javascript"),
        ("/static/js/chart.js", "javascript"),
    ]:
        asset = api_client.get(path)
        assert asset.status_code == 200
        assert mime_part in asset.headers["content-type"]


def test_popular_and_search_endpoints(api_client: TestClient, monkeypatch) -> None:
    pop = api_client.get("/api/stocks/popular")
    assert pop.status_code == 200
    symbols = [item["symbol"] for item in pop.json()["results"]]
    for expected in ("OR.PA", "AI.PA", "AM.PA", "OPM.PA", "MSFT", "^GSPC"):
        assert expected in symbols

    # Search curated catalog without hitting live Yahoo search
    monkeypatch.setattr(
        main.market_service,
        "search",
        lambda q, limit=12: [item for item in main.POPULAR_STOCKS if q.lower() in item.name.lower()][:limit],
    )
    resp = api_client.get("/api/stocks/search?q=air&limit=5")
    assert resp.status_code == 200
    body = resp.json()
    assert body["query"] == "air"
    assert any(item["symbol"] == "AI.PA" for item in body["results"])


def test_search_endpoint_accent_insensitive_without_network(
    api_client: TestClient, monkeypatch
) -> None:
    from backend import market_data

    class EmptySearch:
        def __init__(self, _q: str, **_kwargs) -> None:
            self.quotes = []

    monkeypatch.setattr(market_data.yf, "Search", EmptySearch)
    resp = api_client.get("/api/stocks/search?q=loreal&limit=5")
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert results
    assert results[0]["symbol"] == "OR.PA"


@pytest.mark.parametrize(
    "horizon",
    ["5y", "10y", "20y", "since_2003", "since_1992", "max"],
)
def test_regression_supports_every_preset_horizon(
    api_client: TestClient, monkeypatch, horizon: str
) -> None:
    monkeypatch.setattr(
        main.market_service,
        "get_history",
        lambda sym, interval="1wk": build_synthetic_history(sym),
    )

    resp = api_client.get(f"/api/stocks/OR.PA/regression?horizon={horizon}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["symbol"] == "OR.PA"
    assert data["metrics"]["horizon"] == horizon
    assert data["metrics"]["price_type"] == "adj_close"
    assert data["metrics"]["mode"] == "log"
    assert len(data["series"]) > 100
    assert data["stability"]["status"] == "stable"
    assert [c["horizon_key"] for c in data["comparisons"]] == [
        "10y",
        "20y",
        "since_2003",
        "since_1992",
    ]


def test_regression_modes_price_types_and_intervals(api_client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(
        main.market_service,
        "get_history",
        lambda sym, interval="1wk": build_synthetic_history(sym),
    )

    r_adj = api_client.get("/api/stocks/OR.PA/regression?horizon=20y&price_type=adj_close&mode=log&interval=1wk")
    r_close = api_client.get("/api/stocks/OR.PA/regression?horizon=20y&price_type=close&mode=log&interval=1mo")
    r_linear = api_client.get("/api/stocks/OR.PA/regression?horizon=10y&mode=linear&interval=1d&ddof=0")

    assert r_adj.status_code == 200
    assert r_close.status_code == 200
    assert r_linear.status_code == 200

    assert r_adj.json()["metrics"]["cagr_pct"] > r_close.json()["metrics"]["cagr_pct"]
    assert r_linear.json()["metrics"]["mode"] == "linear"
    assert r_linear.json()["metrics"]["ddof"] == 0


def test_custom_decade_range_and_validation_errors(api_client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(
        main.market_service,
        "get_history",
        lambda sym, interval="1wk": build_synthetic_history(sym),
    )

    ok = api_client.get(
        "/api/stocks/OR.PA/regression?horizon=custom&start_date=2003-01-01&end_date=2012-12-31"
    )
    assert ok.status_code == 200
    metrics = ok.json()["metrics"]
    assert metrics["start_date"].startswith("2003")
    assert metrics["end_date"].startswith("2012")

    inverted = api_client.get(
        "/api/stocks/OR.PA/regression?horizon=custom&start_date=2020-01-01&end_date=2015-01-01"
    )
    assert inverted.status_code == 422

    bad_horizon = api_client.get("/api/stocks/OR.PA/regression?horizon=99y")
    assert bad_horizon.status_code == 422


def test_unknown_symbol_returns_404(api_client: TestClient, monkeypatch) -> None:
    def _raise(*_args, **_kwargs):
        raise MarketDataError("Aucune donnée trouvée")

    monkeypatch.setattr(main.market_service, "get_history", _raise)
    resp = api_client.get("/api/stocks/DOESNOTEXIST99/regression")
    assert resp.status_code == 404
    assert "Aucune donnée trouvée" in resp.json()["detail"]

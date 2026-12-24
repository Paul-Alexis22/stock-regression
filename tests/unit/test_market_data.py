"""Unit tests for MarketDataService: normalization, bounded LRU+TTL cache, slicing, and fallbacks."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from backend import market_data
from backend.market_data import MarketDataError, MarketDataService
from backend.regression import PriceObservation
from tests.conftest import build_synthetic_history

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("or.pa", "OR.PA"),
        ("  msft  ", "MSFT"),
        ("^gspc", "^GSPC"),
        ("BRK-B", "BRK-B"),
        ("NOVO-B.CO", "NOVO-B.CO"),
    ],
)
def test_normalize_symbol_valid(raw: str, expected: str) -> None:
    assert MarketDataService.normalize_symbol(raw) == expected


@pytest.mark.parametrize(
    "bad_symbol",
    [
        "",
        "   ",
        "../etc/passwd",
        "<script>alert(1)</script>",
        "OR.PA;ls",
        "OR.PA OR 1=1",
        "A" * 25,
    ],
)
def test_normalize_symbol_rejects_invalid_or_malicious(bad_symbol: str) -> None:
    with pytest.raises(MarketDataError, match="invalide"):
        MarketDataService.normalize_symbol(bad_symbol)


def test_bounded_lru_cache_evicts_oldest_entry(monkeypatch) -> None:
    service = MarketDataService(ttl_seconds=600, max_size=2)
    calls: list[str] = []

    def fake_fetch(symbol: str, interval: str):
        calls.append(symbol)
        return build_synthetic_history(symbol=symbol, weeks=100)

    monkeypatch.setattr(service, "_fetch_from_yahoo", fake_fetch)

    service.get_history("OR.PA")
    service.get_history("AI.PA")
    # Touch OR.PA so AI.PA becomes the least recently used
    service.get_history("OR.PA")
    # Adding MSFT should evict AI.PA, keeping OR.PA and MSFT
    service.get_history("MSFT")

    assert calls == ["OR.PA", "AI.PA", "MSFT"]
    service.get_history("OR.PA")
    assert calls == ["OR.PA", "AI.PA", "MSFT"]  # still cached
    service.get_history("AI.PA")
    assert calls == ["OR.PA", "AI.PA", "MSFT", "AI.PA"]  # re-fetched after eviction


def test_cache_ttl_expiration_triggers_refetch(monkeypatch) -> None:
    service = MarketDataService(ttl_seconds=10, max_size=8)
    now = {"t": 100.0}
    monkeypatch.setattr(market_data.time, "monotonic", lambda: now["t"])

    calls = 0

    def fake_fetch(symbol: str, interval: str):
        nonlocal calls
        calls += 1
        hist = build_synthetic_history(symbol=symbol, weeks=20)
        hist.fetched_at = now["t"]
        return hist

    monkeypatch.setattr(service, "_fetch_from_yahoo", fake_fetch)

    service.get_history("OR.PA")
    now["t"] = 105.0
    service.get_history("OR.PA")
    assert calls == 1

    now["t"] = 115.0
    service.get_history("OR.PA")
    assert calls == 2


def test_yahoo_fetch_fallback_recovers_when_max_returns_empty(monkeypatch) -> None:
    service = MarketDataService()
    attempted_kwargs: list[dict] = []

    class FakeTicker:
        info = {"shortName": "Air Liquide", "exchange": "PAR", "currency": "EUR"}

        def history(self, **kwargs):
            attempted_kwargs.append(kwargs)
            if kwargs.get("period") == "max" or kwargs.get("start") == "1990-01-01":
                return pd.DataFrame()
            idx = pd.to_datetime(["2020-01-06", "2021-01-04", "2022-01-03", "2023-01-02"])
            return pd.DataFrame(
                {"Close": [100.0, 110.0, 120.0, 130.0], "Adj Close": [95.0, 108.0, 120.0, 132.0]},
                index=idx,
            )

    monkeypatch.setattr(market_data.yf, "Ticker", lambda sym: FakeTicker())

    hist = service.get_history("AI.PA", interval="1wk")
    assert len(attempted_kwargs) == 3  # max -> 1990-01-01 -> 20y
    assert attempted_kwargs[2]["period"] == "20y"
    assert len(hist.close_series) == 4
    assert len(hist.adj_close_series) == 4


def test_slice_years_and_slice_date_range() -> None:
    start = date(2000, 1, 1)
    series = [
        PriceObservation(obs_date=start + timedelta(days=i * 365), price=10.0 + i)
        for i in range(25)
    ]

    sliced_10 = MarketDataService.slice_years(series, 10)
    assert sliced_10[0].obs_date >= date(2013, 12, 1)
    assert sliced_10[-1] == series[-1]

    ranged = MarketDataService.slice_date_range(series, date(2005, 1, 1), date(2015, 1, 1))
    assert all(date(2005, 1, 1) <= obs.obs_date <= date(2015, 1, 1) for obs in ranged)


def test_search_deduplicates_and_filters_invalid_live_symbols(monkeypatch) -> None:
    service = MarketDataService()

    class FakeSearch:
        def __init__(self, _q: str, max_results: int = 12) -> None:
            self.quotes = [
                {"symbol": "OR.PA", "shortname": "L'Oreal Duplicate", "quoteType": "EQUITY"},
                {"symbol": "BAD SYMBOL!!", "shortname": "Invalid", "quoteType": "EQUITY"},
                {"symbol": "RACE.MI", "shortname": "Ferrari N.V.", "exchDisp": "Milan", "quoteType": "EQUITY"},
                {"symbol": "BTC-USD", "shortname": "Bitcoin", "quoteType": "CRYPTOCURRENCY"},
            ]

    monkeypatch.setattr(market_data.yf, "Search", FakeSearch)
    results = service.search("or", limit=10)
    symbols = [r.symbol for r in results]
    assert symbols.count("OR.PA") == 1
    assert "RACE.MI" in symbols
    assert "BAD SYMBOL!!" not in symbols
    assert "BTC-USD" not in symbols

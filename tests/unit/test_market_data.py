"""Unit tests for MarketDataService: normalization, bounded LRU+TTL cache, slicing, and fallbacks."""

from __future__ import annotations

import threading
import time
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
    service = MarketDataService(yahoo_timeout=4.5)
    attempted_kwargs: list[dict] = []

    class FakeTicker:
        history_metadata = {"shortName": "Air Liquide", "fullExchangeName": "Paris", "currency": "EUR"}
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
    assert attempted_kwargs[2]["actions"] is False
    assert attempted_kwargs[2]["timeout"] == 4.5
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
    service = MarketDataService(yahoo_timeout=5.0)
    captured_kwargs: dict = {}

    class FakeSearch:
        def __init__(self, _q: str, **kwargs) -> None:
            captured_kwargs.update(kwargs)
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
    assert captured_kwargs["news_count"] == 0
    assert captured_kwargs["lists_count"] == 0
    assert captured_kwargs["recommended"] == 0
    assert captured_kwargs["include_cb"] is False
    assert captured_kwargs["timeout"] == 5.0


def test_search_accent_insensitive_and_ranked(monkeypatch) -> None:
    service = MarketDataService()

    class EmptySearch:
        def __init__(self, _q: str, **_kwargs) -> None:
            self.quotes = []

    monkeypatch.setattr(market_data.yf, "Search", EmptySearch)

    loreal = service.search("loreal", limit=5)
    assert loreal[0].symbol == "OR.PA"

    hermes = service.search("hermes", limit=5)
    assert hermes[0].symbol == "RMS.PA"

    exact = service.search("ai.pa", limit=5)
    assert exact[0].symbol == "AI.PA"


def test_search_skips_live_yahoo_for_single_char_or_exact_popular_symbol(monkeypatch) -> None:
    service = MarketDataService()

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("yf.Search should not be called")

    monkeypatch.setattr(market_data.yf, "Search", fail_if_called)

    single = service.search("a", limit=10)
    assert single  # served purely from curated catalog

    exact = service.search("OR.PA", limit=10)
    assert exact[0].symbol == "OR.PA"


def test_search_cache_lru_ttl_and_no_cache_on_error(monkeypatch) -> None:
    service = MarketDataService(search_ttl_seconds=10, search_max_size=2)
    now = {"t": 100.0}
    monkeypatch.setattr(market_data.time, "monotonic", lambda: now["t"])
    calls: list[str] = []
    should_fail = {"flag": False}

    class FakeSearch:
        def __init__(self, q: str, **_kwargs) -> None:
            calls.append(q)
            if should_fail["flag"]:
                raise RuntimeError("transient yahoo timeout")
            self.quotes = [
                {"symbol": f"{q.upper()[:4]}.PA", "shortname": f"Corp {q}", "exchDisp": "Paris", "quoteType": "EQUITY"}
            ]

    monkeypatch.setattr(market_data.yf, "Search", FakeSearch)

    # First query hits Yahoo, second hits cache
    service.search("ferrari", limit=5)
    service.search("FERRARI", limit=5)
    assert calls == ["ferrari"]

    # Transient failure must NOT be cached
    should_fail["flag"] = True
    service.search("danone", limit=5)
    should_fail["flag"] = False
    res = service.search("danone", limit=5)
    assert calls == ["ferrari", "danone", "danone"]
    assert any(item.symbol == "DANO.PA" for item in res)

    # Cache capacity is 2 (ferrari, danone); adding third evicts ferrari
    service.search("michelin", limit=5)
    service.search("danone", limit=5)  # still cached
    assert len(calls) == 4
    service.search("ferrari", limit=5)  # re-fetched after LRU eviction
    assert len(calls) == 5

    # TTL expiration forces refetch
    now["t"] = 120.0
    service.search("ferrari", limit=5)
    assert len(calls) == 6


def test_resolve_metadata_prefers_history_metadata_without_calling_ticker_info(monkeypatch) -> None:
    service = MarketDataService()

    class FastTicker:
        history_metadata = {
            "shortName": "BNP Paribas",
            "fullExchangeName": "Euronext Paris",
            "currency": "EUR",
        }

        @property
        def info(self):
            raise AssertionError("ticker.info should not be called when history_metadata is complete")

        def history(self, **_kwargs):
            idx = pd.to_datetime(["2020-01-06", "2021-01-04", "2022-01-03", "2023-01-02"])
            return pd.DataFrame(
                {"Close": [50.0, 55.0, 60.0, 65.0], "Adj Close": [45.0, 52.0, 58.0, 65.0]},
                index=idx,
            )

    monkeypatch.setattr(market_data.yf, "Ticker", lambda _sym: FastTicker())

    hist = service.get_history("BNP.PA", interval="1wk")
    assert hist.name == "BNP Paribas"
    assert hist.exchange == "Euronext Paris"
    assert hist.currency == "EUR"


def test_resolve_metadata_uses_search_cache_and_falls_back_to_info_only_when_needed(monkeypatch) -> None:
    service = MarketDataService()

    class SearchStub:
        def __init__(self, _q: str, **_kwargs) -> None:
            self.quotes = [
                {"symbol": "BNP.PA", "shortname": "BNP Paribas SA", "exchDisp": "Paris", "quoteType": "EQUITY"}
            ]

    monkeypatch.setattr(market_data.yf, "Search", SearchStub)
    service.search("bnp", limit=5)

    # history_metadata provides currency, search cache already provided name/exchange -> no ticker.info!
    class PartialMetaTicker:
        history_metadata = {"currency": "EUR"}

        @property
        def info(self):
            raise AssertionError("ticker.info should not be called when cache + history_metadata suffice")

    name, exch, curr = service._resolve_metadata("BNP.PA", PartialMetaTicker())
    assert (name, exch, curr) == ("BNP Paribas SA", "Paris", "EUR")

    # Completely unknown ticker with empty history_metadata falls back to ticker.info
    class FallbackTicker:
        history_metadata = {}
        info = {"shortName": "Unknown Corp", "exchange": "NYSE", "currency": "USD"}

    name2, exch2, curr2 = service._resolve_metadata("UNKN", FallbackTicker())
    assert (name2, exch2, curr2) == ("Unknown Corp", "NYSE", "USD")


def test_get_history_single_flight_deduplicates_concurrent_fetches(monkeypatch) -> None:
    service = MarketDataService(ttl_seconds=600, max_size=8)
    fetch_count = 0
    count_lock = threading.Lock()
    barrier = threading.Barrier(2)

    def slow_fetch(symbol: str, interval: str):
        nonlocal fetch_count
        with count_lock:
            fetch_count += 1
        time.sleep(0.08)
        return build_synthetic_history(symbol=symbol, weeks=50)

    monkeypatch.setattr(service, "_fetch_from_yahoo", slow_fetch)
    results: list = []

    def worker() -> None:
        barrier.wait()
        results.append(service.get_history("BNP.PA", interval="1wk"))

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert len(results) == 2
    assert fetch_count == 1
    assert not service._inflight_locks

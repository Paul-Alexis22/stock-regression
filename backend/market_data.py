"""Market data service powered by Yahoo Finance (yfinance) with TTL caching."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import yfinance as yf

from backend.models import IntervalType, PriceType, StockSearchItem
from backend.regression import PriceObservation

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "1800"))
CACHE_MAX_SIZE = int(os.getenv("CACHE_MAX_SIZE", "256"))
SEARCH_CACHE_TTL_SECONDS = int(os.getenv("SEARCH_CACHE_TTL_SECONDS", "600"))
SEARCH_CACHE_MAX_SIZE = int(os.getenv("SEARCH_CACHE_MAX_SIZE", "256"))
METADATA_CACHE_MAX_SIZE = 512
YAHOO_TIMEOUT_SECONDS = float(os.getenv("YAHOO_TIMEOUT_SECONDS", "6"))

SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9^.=_-]{1,20}$")


def _normalize_search_text(text: str) -> str:
    """Fold accents, lowercase, and strip apostrophes/hyphens for flexible ticker/name matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return without_marks.lower().replace("'", "").replace("\u2019", "").replace("-", "").strip()


# Popular equities frequently analyzed with Hiboo-style long-term regression (PEA / EU / US / Indices)
POPULAR_STOCKS: list[StockSearchItem] = [
    StockSearchItem(symbol="OR.PA", name="L'Oréal", exchange="Euronext Paris", currency="EUR", sector="Consommation"),
    StockSearchItem(symbol="AI.PA", name="Air Liquide", exchange="Euronext Paris", currency="EUR", sector="Industrie & Gaz"),
    StockSearchItem(symbol="MC.PA", name="LVMH", exchange="Euronext Paris", currency="EUR", sector="Luxe"),
    StockSearchItem(symbol="RMS.PA", name="Hermès International", exchange="Euronext Paris", currency="EUR", sector="Luxe"),
    StockSearchItem(symbol="SU.PA", name="Schneider Electric", exchange="Euronext Paris", currency="EUR", sector="Énergie & Industrie"),
    StockSearchItem(symbol="EL.PA", name="EssilorLuxottica", exchange="Euronext Paris", currency="EUR", sector="Santé & Optique"),
    StockSearchItem(symbol="DSY.PA", name="Dassault Systèmes", exchange="Euronext Paris", currency="EUR", sector="Logiciels"),
    StockSearchItem(symbol="SAF.PA", name="Safran", exchange="Euronext Paris", currency="EUR", sector="Aéronautique"),
    StockSearchItem(symbol="AM.PA", name="Dassault Aviation", exchange="Euronext Paris", currency="EUR", sector="Aéronautique & Défense"),
    StockSearchItem(symbol="OPM.PA", name="OPmobility", exchange="Euronext Paris", currency="EUR", sector="Équipementier auto"),
    StockSearchItem(symbol="LR.PA", name="Legrand", exchange="Euronext Paris", currency="EUR", sector="Industrie"),
    StockSearchItem(symbol="TTE.PA", name="TotalEnergies", exchange="Euronext Paris", currency="EUR", sector="Énergie"),
    StockSearchItem(symbol="DG.PA", name="Vinci", exchange="Euronext Paris", currency="EUR", sector="Infrastructures"),
    StockSearchItem(symbol="SAN.PA", name="Sanofi", exchange="Euronext Paris", currency="EUR", sector="Santé"),
    StockSearchItem(symbol="ASML.AS", name="ASML Holding", exchange="Euronext Amsterdam", currency="EUR", sector="Semi-conducteurs"),
    StockSearchItem(symbol="NOVO-B.CO", name="Novo Nordisk", exchange="Copenhagen", currency="DKK", sector="Santé"),
    StockSearchItem(symbol="SAP.DE", name="SAP SE", exchange="XETRA", currency="EUR", sector="Logiciels"),
    StockSearchItem(symbol="NESN.SW", name="Nestlé", exchange="SIX Swiss", currency="CHF", sector="Consommation"),
    StockSearchItem(symbol="MSFT", name="Microsoft Corporation", exchange="NASDAQ", currency="USD", sector="Technologie"),
    StockSearchItem(symbol="AAPL", name="Apple Inc.", exchange="NASDAQ", currency="USD", sector="Technologie"),
    StockSearchItem(symbol="GOOGL", name="Alphabet Inc.", exchange="NASDAQ", currency="USD", sector="Technologie"),
    StockSearchItem(symbol="NVDA", name="NVIDIA Corporation", exchange="NASDAQ", currency="USD", sector="Semi-conducteurs"),
    StockSearchItem(symbol="AMZN", name="Amazon.com Inc.", exchange="NASDAQ", currency="USD", sector="Technologie"),
    StockSearchItem(symbol="V", name="Visa Inc.", exchange="NYSE", currency="USD", sector="Finance"),
    StockSearchItem(symbol="MA", name="Mastercard Inc.", exchange="NYSE", currency="USD", sector="Finance"),
    StockSearchItem(symbol="COST", name="Costco Wholesale", exchange="NASDAQ", currency="USD", sector="Distribution"),
    StockSearchItem(symbol="BRK-B", name="Berkshire Hathaway B", exchange="NYSE", currency="USD", sector="Conglomérat"),
    StockSearchItem(symbol="^FCHI", name="CAC 40", exchange="Euronext Paris", currency="EUR", sector="Indice"),
    StockSearchItem(symbol="^GSPC", name="S&P 500", exchange="US Index", currency="USD", sector="Indice"),
]

POPULAR_BY_SYMBOL: dict[str, StockSearchItem] = {
    item.symbol.upper(): item for item in POPULAR_STOCKS
}

# Precomputed normalized index for fast accent-insensitive local autocomplete
_POPULAR_SEARCH_INDEX: list[tuple[StockSearchItem, str, str, str]] = [
    (
        item,
        _normalize_search_text(item.symbol),
        _normalize_search_text(item.name),
        _normalize_search_text(item.sector),
    )
    for item in POPULAR_STOCKS
]


@dataclass
class CachedHistory:
    symbol: str
    name: str
    exchange: str
    currency: str
    close_series: list[PriceObservation]
    adj_close_series: list[PriceObservation]
    fetched_at: float


class MarketDataError(Exception):
    """Raised when stock history cannot be retrieved or is empty."""


class MarketDataService:
    """Thread-safe Yahoo Finance client with bounded in-memory LRU + TTL caches (no database)."""

    def __init__(
        self,
        ttl_seconds: int = CACHE_TTL_SECONDS,
        max_size: int = CACHE_MAX_SIZE,
        search_ttl_seconds: int = SEARCH_CACHE_TTL_SECONDS,
        search_max_size: int = SEARCH_CACHE_MAX_SIZE,
        yahoo_timeout: float = YAHOO_TIMEOUT_SECONDS,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_size = max(1, max_size)
        self._search_ttl = search_ttl_seconds
        self._search_max_size = max(1, search_max_size)
        self._yahoo_timeout = yahoo_timeout
        self._cache: OrderedDict[tuple[str, str], CachedHistory] = OrderedDict()
        self._search_cache: OrderedDict[tuple[str, int], tuple[float, list[StockSearchItem]]] = OrderedDict()
        self._metadata_cache: OrderedDict[str, tuple[str, str, str]] = OrderedDict()
        self._inflight_locks: dict[tuple[str, str], threading.Lock] = {}
        self._lock = threading.Lock()

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()
            self._search_cache.clear()
            self._metadata_cache.clear()
            self._inflight_locks.clear()

    def _store_metadata(self, symbol: str, name: str, exchange: str, currency: str) -> None:
        """Store or enrich bounded LRU ticker metadata without overwriting known currency."""
        with self._lock:
            existing = self._metadata_cache.get(symbol)
            if existing:
                old_name, old_exchange, old_currency = existing
                merged_name = name if (name and name != symbol) else old_name
                merged_exchange = exchange or old_exchange
                merged_currency = currency or old_currency
                self._metadata_cache[symbol] = (merged_name, merged_exchange, merged_currency)
                self._metadata_cache.move_to_end(symbol)
            else:
                self._metadata_cache[symbol] = (name, exchange, currency)
                self._metadata_cache.move_to_end(symbol)
                while len(self._metadata_cache) > METADATA_CACHE_MAX_SIZE:
                    self._metadata_cache.popitem(last=False)

    @staticmethod
    def normalize_symbol(raw_symbol: str) -> str:
        symbol = raw_symbol.strip().upper()
        if not symbol or not SYMBOL_PATTERN.match(symbol):
            raise MarketDataError(
                f"Symbole boursier invalide : '{raw_symbol}'. Utilisez un ticker Yahoo Finance (ex: OR.PA, AAPL, MSFT)."
            )
        return symbol

    def search(self, query: str, limit: int = 12) -> list[StockSearchItem]:
        """Search stocks combining ranked curated list and cached live Yahoo Finance search."""
        cleaned = query.strip()
        if not cleaned:
            return POPULAR_STOCKS[:limit]

        norm_q = _normalize_search_text(cleaned)
        if not norm_q:
            return POPULAR_STOCKS[:limit]

        cache_key = (norm_q, limit)
        now = time.monotonic()

        with self._lock:
            cached = self._search_cache.get(cache_key)
            if cached:
                cached_at, cached_items = cached
                if (now - cached_at) < self._search_ttl:
                    self._search_cache.move_to_end(cache_key)
                    return list(cached_items)
                del self._search_cache[cache_key]

        # 1. Ranked accent-insensitive match in curated popular list first
        upper_q = cleaned.upper()
        ranked_matches: list[tuple[int, int, StockSearchItem]] = []
        for idx, (item, norm_sym, norm_name, norm_sector) in enumerate(_POPULAR_SEARCH_INDEX):
            if item.symbol.upper() == upper_q:
                rank = 0
            elif norm_sym.startswith(norm_q):
                rank = 1
            elif norm_name.startswith(norm_q):
                rank = 2
            elif norm_q in norm_sym or norm_q in norm_name or norm_q in norm_sector:
                rank = 3
            else:
                continue
            ranked_matches.append((rank, idx, item))

        ranked_matches.sort(key=lambda entry: (entry[0], entry[1]))
        results: list[StockSearchItem] = [entry[2] for entry in ranked_matches]
        seen: set[str] = {item.symbol.upper() for item in results}

        # 2. Live Yahoo Finance autocomplete only when needed for global coverage
        skip_live = (
            len(results) >= limit
            or len(cleaned) < 2
            or upper_q in POPULAR_BY_SYMBOL
        )
        live_failed = False

        if not skip_live:
            try:
                search_obj = yf.Search(
                    cleaned,
                    max_results=limit,
                    news_count=0,
                    lists_count=0,
                    recommended=0,
                    include_cb=False,
                    timeout=self._yahoo_timeout,
                )
                quotes = getattr(search_obj, "quotes", None) or []
                for quote in quotes:
                    symbol = str(quote.get("symbol") or "").upper()
                    if not symbol or symbol in seen or not SYMBOL_PATTERN.match(symbol):
                        continue
                    quote_type = str(quote.get("quoteType") or "").upper()
                    if quote_type and quote_type not in {"EQUITY", "ETF", "INDEX"}:
                        continue
                    name = str(
                        quote.get("shortname")
                        or quote.get("longname")
                        or symbol
                    )
                    exchange = str(quote.get("exchDisp") or quote.get("exchange") or "")
                    sector = str(quote.get("sectorDisp") or quote.get("sector") or quote_type.title())
                    self._store_metadata(symbol, name, exchange, "")
                    results.append(
                        StockSearchItem(
                            symbol=symbol,
                            name=name,
                            exchange=exchange,
                            currency="",
                            sector=sector,
                        )
                    )
                    seen.add(symbol)
                    if len(results) >= limit:
                        break
            except Exception as exc:  # pragma: no cover - network dependent
                live_failed = True
                logger.warning("Yahoo Finance live search failed for '%s': %s", cleaned, exc)

        final_results = results[:limit]
        if not live_failed:
            with self._lock:
                self._search_cache[cache_key] = (time.monotonic(), final_results)
                self._search_cache.move_to_end(cache_key)
                while len(self._search_cache) > self._search_max_size:
                    self._search_cache.popitem(last=False)

        return list(final_results)

    def get_history(self, raw_symbol: str, interval: IntervalType = "1wk") -> CachedHistory:
        """Fetch full available history with single-flight locking and LRU+TTL cache."""
        symbol = self.normalize_symbol(raw_symbol)
        cache_key = (symbol, interval)
        now = time.monotonic()

        with self._lock:
            cached = self._cache.get(cache_key)
            if cached and (now - cached.fetched_at) < self._ttl:
                self._cache.move_to_end(cache_key)
                return cached
            if cached:
                del self._cache[cache_key]

            key_lock = self._inflight_locks.get(cache_key)
            if key_lock is None:
                key_lock = threading.Lock()
                self._inflight_locks[cache_key] = key_lock

        with key_lock:
            try:
                now = time.monotonic()
                with self._lock:
                    cached = self._cache.get(cache_key)
                    if cached and (now - cached.fetched_at) < self._ttl:
                        self._cache.move_to_end(cache_key)
                        return cached

                fetched = self._fetch_from_yahoo(symbol, interval)

                with self._lock:
                    self._cache[cache_key] = fetched
                    self._cache.move_to_end(cache_key)
                    while len(self._cache) > self._max_size:
                        self._cache.popitem(last=False)
                return fetched
            finally:
                with self._lock:
                    if self._inflight_locks.get(cache_key) is key_lock:
                        del self._inflight_locks[cache_key]

    def _fetch_from_yahoo(self, symbol: str, interval: IntervalType) -> CachedHistory:
        ticker = yf.Ticker(symbol)
        df = None
        last_exc: Exception | None = None

        # Some Yahoo Finance endpoints intermittently return empty for period1/period2
        # (used by period="max" and start=...) on specific Euronext tickers; fall back
        # to explicit range-based periods ("20y", "10y"). actions=False omits dividend/split
        # event columns while preserving "Adj Close" for total-return calculations.
        fetch_attempts = (
            {"period": "max", "interval": interval, "auto_adjust": False, "actions": False, "timeout": self._yahoo_timeout},
            {"start": "1990-01-01", "interval": interval, "auto_adjust": False, "actions": False, "timeout": self._yahoo_timeout},
            {"period": "20y", "interval": interval, "auto_adjust": False, "actions": False, "timeout": self._yahoo_timeout},
            {"period": "10y", "interval": interval, "auto_adjust": False, "actions": False, "timeout": self._yahoo_timeout},
        )
        for kwargs in fetch_attempts:
            try:
                candidate = ticker.history(**kwargs)
                if candidate is not None and not candidate.empty:
                    df = candidate
                    break
            except Exception as exc:
                last_exc = exc

        if df is None or df.empty:
            if last_exc is not None:
                raise MarketDataError(
                    f"Impossible de récupérer l'historique Yahoo Finance pour '{symbol}'."
                ) from last_exc
            raise MarketDataError(
                f"Aucune donnée boursière trouvée pour le symbole '{symbol}'. Vérifiez le ticker (ex: OR.PA pour L'Oréal, AAPL pour Apple)."
            )

        close_series: list[PriceObservation] = []
        adj_close_series: list[PriceObservation] = []

        obs_dates = [
            idx.date() if hasattr(idx, "date") else date.fromisoformat(str(idx)[:10])
            for idx in df.index
        ]
        close_vals = df["Close"].tolist() if "Close" in df.columns else [None] * len(obs_dates)
        adj_vals = df["Adj Close"].tolist() if "Adj Close" in df.columns else close_vals

        for obs_date, raw_close, raw_adj in zip(obs_dates, close_vals, adj_vals, strict=True):
            close_val = self._safe_float(raw_close)
            adj_val = self._safe_float(raw_adj)

            if close_val is not None and close_val > 0:
                close_series.append(PriceObservation(obs_date=obs_date, price=close_val))
            if adj_val is not None and adj_val > 0:
                adj_close_series.append(PriceObservation(obs_date=obs_date, price=adj_val))

        if not close_series:
            raise MarketDataError(
                f"Historique vide ou invalide pour le symbole '{symbol}'."
            )
        if not adj_close_series:
            adj_close_series = list(close_series)

        name, exchange, currency = self._resolve_metadata(symbol, ticker)

        return CachedHistory(
            symbol=symbol,
            name=name,
            exchange=exchange,
            currency=currency,
            close_series=close_series,
            adj_close_series=adj_close_series,
            fetched_at=time.monotonic(),
        )

    def _resolve_metadata(self, symbol: str, ticker: Any) -> tuple[str, str, str]:
        curated = POPULAR_BY_SYMBOL.get(symbol)
        if curated:
            return curated.name, curated.exchange, curated.currency or "USD"

        with self._lock:
            cached_meta = self._metadata_cache.get(symbol)
            if cached_meta:
                self._metadata_cache.move_to_end(symbol)

        name = cached_meta[0] if cached_meta else ""
        exchange = cached_meta[1] if cached_meta else ""
        currency = cached_meta[2] if cached_meta else ""

        # Read history_metadata populated during ticker.history() (zero extra network calls)
        try:
            hm = getattr(ticker, "history_metadata", None) or {}
            if isinstance(hm, dict):
                hm_name = str(hm.get("shortName") or hm.get("longName") or "").strip()
                hm_exchange = str(hm.get("fullExchangeName") or hm.get("exchangeName") or "").strip()
                hm_currency = str(hm.get("currency") or "").strip()
                if not name or name == symbol:
                    name = hm_name or name
                if not exchange:
                    exchange = hm_exchange
                if not currency:
                    currency = hm_currency
        except Exception as exc:
            logger.debug("Yahoo history_metadata lookup failed for '%s': %s", symbol, exc)

        # Slow fallback to ticker.info only when human name or currency is still missing
        if not name or name == symbol or not currency:
            try:
                info = ticker.info or {}
                if not name or name == symbol:
                    name = str(info.get("shortName") or info.get("longName") or name)
                if not exchange:
                    exchange = str(info.get("exchange") or exchange)
                if not currency:
                    currency = str(info.get("currency") or currency)
            except Exception as exc:
                logger.debug("Yahoo metadata lookup fallback for '%s': %s", symbol, exc)

        final_name = name or symbol
        final_exchange = exchange
        final_currency = currency or "USD"
        self._store_metadata(symbol, final_name, final_exchange, final_currency)
        return final_name, final_exchange, final_currency

    @staticmethod
    def _safe_float(value: Any) -> float | None:
        if value is None:
            return None
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            return None
        if parsed != parsed:  # NaN check
            return None
        return parsed

    @staticmethod
    def slice_years(
        series: list[PriceObservation],
        years: int | None,
    ) -> list[PriceObservation]:
        """Slice observations to the last N years relative to the latest available date."""
        if not series or years is None:
            return list(series)

        latest_date = series[-1].obs_date
        cutoff_date = latest_date - timedelta(days=int(round(years * 365.25)))
        sliced = [obs for obs in series if obs.obs_date >= cutoff_date]
        return sliced if len(sliced) >= 3 else list(series)

    @staticmethod
    def slice_date_range(
        series: list[PriceObservation],
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[PriceObservation]:
        """Slice observations between optional inclusive start_date and end_date."""
        sliced = [
            obs
            for obs in series
            if (start_date is None or obs.obs_date >= start_date)
            and (end_date is None or obs.obs_date <= end_date)
        ]
        return sliced

    @staticmethod
    def select_price_series(
        history: CachedHistory,
        price_type: PriceType,
    ) -> list[PriceObservation]:
        return history.adj_close_series if price_type == "adj_close" else history.close_series

"""Market data service powered by Yahoo Finance (yfinance) with TTL caching."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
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

SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9^.=_-]{1,20}$")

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
    """Thread-safe Yahoo Finance client with bounded in-memory LRU + TTL cache."""

    def __init__(
        self,
        ttl_seconds: int = CACHE_TTL_SECONDS,
        max_size: int = CACHE_MAX_SIZE,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_size = max(1, max_size)
        self._cache: OrderedDict[tuple[str, str], CachedHistory] = OrderedDict()
        self._lock = threading.Lock()

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    @staticmethod
    def normalize_symbol(raw_symbol: str) -> str:
        symbol = raw_symbol.strip().upper()
        if not symbol or not SYMBOL_PATTERN.match(symbol):
            raise MarketDataError(
                f"Symbole boursier invalide : '{raw_symbol}'. Utilisez un ticker Yahoo Finance (ex: OR.PA, AAPL, MSFT)."
            )
        return symbol

    def search(self, query: str, limit: int = 12) -> list[StockSearchItem]:
        """Search stocks combining curated PEA/EU/US list and live Yahoo Finance search."""
        cleaned = query.strip()
        if not cleaned:
            return POPULAR_STOCKS[:limit]

        q_lower = cleaned.lower()
        results: list[StockSearchItem] = []
        seen: set[str] = set()

        # 1. Exact or prefix match in curated popular list first
        for item in POPULAR_STOCKS:
            if (
                q_lower in item.symbol.lower()
                or q_lower in item.name.lower()
                or q_lower in item.sector.lower()
            ):
                results.append(item)
                seen.add(item.symbol.upper())

        # 2. Live Yahoo Finance autocomplete for global ticker coverage
        if len(results) < limit:
            try:
                search_obj = yf.Search(cleaned, max_results=limit)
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
                logger.warning("Yahoo Finance live search failed for '%s': %s", cleaned, exc)

        return results[:limit]

    def get_history(self, raw_symbol: str, interval: IntervalType = "1wk") -> CachedHistory:
        """Fetch full available history for a ticker & interval, serving from cache when fresh."""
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

        fetched = self._fetch_from_yahoo(symbol, interval)

        with self._lock:
            self._cache[cache_key] = fetched
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self._max_size:
                self._cache.popitem(last=False)
        return fetched

    def _fetch_from_yahoo(self, symbol: str, interval: IntervalType) -> CachedHistory:
        ticker = yf.Ticker(symbol)
        df = None
        last_exc: Exception | None = None

        # Some Yahoo Finance endpoints intermittently return empty for period1/period2
        # (used by period="max" and start=...) on specific Euronext tickers; fall back
        # to explicit range-based periods ("20y", "10y").
        fetch_attempts = (
            {"period": "max", "interval": interval, "auto_adjust": False},
            {"start": "1990-01-01", "interval": interval, "auto_adjust": False},
            {"period": "20y", "interval": interval, "auto_adjust": False},
            {"period": "10y", "interval": interval, "auto_adjust": False},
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

        has_adj = "Adj Close" in df.columns
        for idx, row in df.iterrows():
            obs_date = idx.date() if hasattr(idx, "date") else date.fromisoformat(str(idx)[:10])
            close_val = self._safe_float(row.get("Close"))
            adj_val = self._safe_float(row.get("Adj Close")) if has_adj else close_val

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

    @staticmethod
    def _resolve_metadata(symbol: str, ticker: Any) -> tuple[str, str, str]:
        curated = POPULAR_BY_SYMBOL.get(symbol)
        if curated:
            return curated.name, curated.exchange, curated.currency or "USD"

        name = symbol
        exchange = ""
        currency = ""
        try:
            info = ticker.info or {}
            name = str(info.get("shortName") or info.get("longName") or name)
            exchange = str(info.get("exchange") or exchange)
            currency = str(info.get("currency") or currency)
        except Exception as exc:
            logger.debug("Yahoo metadata lookup fallback for '%s': %s", symbol, exc)

        return name, exchange, currency or "USD"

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

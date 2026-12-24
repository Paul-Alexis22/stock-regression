"""Pydantic schemas for the stock regression API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RegressionMode = Literal["log", "linear"]
PriceType = Literal["close", "adj_close"]
IntervalType = Literal["1d", "1wk", "1mo"]
ValuationCode = Literal[
    "deep_discount",
    "discount",
    "fair",
    "premium",
    "deep_premium",
]


class StockSearchItem(BaseModel):
    symbol: str = Field(..., description="Symbole Yahoo Finance (ex: OR.PA, AAPL)")
    name: str = Field(..., description="Nom de la société")
    exchange: str = Field("", description="Place boursière")
    currency: str = Field("", description="Devise de cotation")
    sector: str = Field("", description="Secteur ou catégorie")


class StockSearchResponse(BaseModel):
    query: str
    results: list[StockSearchItem]


class RegressionPoint(BaseModel):
    date: str
    price: float
    regression: float
    upper_1s: float
    lower_1s: float
    upper_2s: float
    lower_2s: float
    z_score: float
    deviation_pct: float


class RegressionMetrics(BaseModel):
    mode: RegressionMode
    price_type: PriceType
    interval: IntervalType
    requested_years: int | None
    actual_years: float
    observations: int
    start_date: str
    end_date: str
    start_price: float
    current_price: float
    theoretical_price: float
    cagr_pct: float | None
    total_return_pct: float
    r_squared: float
    sigma: float
    band_1s_up_pct: float | None
    band_1s_down_pct: float | None
    deviation_pct: float
    z_score: float
    valuation_code: ValuationCode
    valuation_label: str
    slope: float
    intercept: float
    ddof: int


class HorizonComparison(BaseModel):
    years: int
    actual_years: float
    cagr_pct: float | None
    r_squared: float
    z_score: float
    deviation_pct: float
    theoretical_price: float
    valuation_code: ValuationCode
    valuation_label: str


class StockRegressionResponse(BaseModel):
    symbol: str
    name: str
    exchange: str
    currency: str
    metrics: RegressionMetrics
    comparisons: list[HorizonComparison]
    series: list[RegressionPoint]
    methodology_notes: list[str]

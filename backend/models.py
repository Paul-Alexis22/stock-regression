"""Pydantic schemas for the Hiboo-style stock regression API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RegressionMode = Literal["log", "linear"]
PriceType = Literal["adj_close", "close"]
IntervalType = Literal["1d", "1wk", "1mo"]
HorizonType = Literal["5y", "10y", "20y", "since_2003", "since_1992", "max", "custom"]
ValuationCode = Literal[
    "manifest_opportunity",
    "discount",
    "normal",
    "overvalued",
    "manifest_overvalued",
]
VolatilityLevel = Literal["calm", "moderate", "high"]
StabilityStatus = Literal["stable", "accelerating", "slowing", "divergent", "insufficient"]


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
    horizon: HorizonType
    requested_years: int | None
    actual_years: float
    observations: int
    start_date: str
    end_date: str
    min_available_date: str
    max_available_date: str
    start_price: float
    current_price: float
    theoretical_price: float
    cagr_pct: float | None = Field(
        None, description="Pente annuelle de la droite de régression (exp(beta) - 1)"
    )
    point_to_point_cagr_pct: float | None = Field(
        None, description="Performance annualisée réelle point à point entre début et fin"
    )
    total_return_pct: float
    r_squared: float
    sigma: float = Field(..., description="Écart-type des résidus (en log pour le modèle Hiboo)")
    hiboo_volatility_pct: float | None = Field(
        None, description="Taille d'un écart-type Hiboo = (exp(sigma) - 1) * 100 (repère marché ~28-30%)"
    )
    volatility_level: VolatilityLevel
    volatility_label: str
    band_1s_up_pct: float | None
    band_1s_down_pct: float | None
    deviation_pct: float
    z_score: float
    valuation_code: ValuationCode
    valuation_label: str
    valuation_probability: str
    slope: float
    intercept: float
    ddof: int


class HorizonComparison(BaseModel):
    horizon_key: str
    label: str
    actual_years: float
    cagr_pct: float | None
    hiboo_volatility_pct: float | None
    r_squared: float
    z_score: float
    deviation_pct: float
    theoretical_price: float
    valuation_code: ValuationCode
    valuation_label: str


class StabilityCheck(BaseModel):
    status: StabilityStatus
    title: str
    detail: str
    cagr_10y_pct: float | None = None
    cagr_20y_pct: float | None = None
    delta_pp: float | None = None
    has_20y_history: bool = False


class StockRegressionResponse(BaseModel):
    symbol: str
    name: str
    exchange: str
    currency: str
    metrics: RegressionMetrics
    stability: StabilityCheck
    comparisons: list[HorizonComparison]
    series: list[RegressionPoint]
    methodology_notes: list[str]

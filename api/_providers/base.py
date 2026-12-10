"""Provider-agnostic contracts and data models for Price-to-Book (P/B) data."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """Base error raised by a P/B data provider."""

    status_code: int = 502


class SymbolNotFoundError(ProviderError):
    """Raised when a requested ticker/symbol cannot be found."""

    status_code: int = 404


class RateLimitError(ProviderError):
    """Raised when an upstream free API rate-limits requests."""

    status_code: int = 429


@dataclass(frozen=True)
class SearchResult:
    symbol: str
    name: str
    exchange: str = ""
    asset_type: str = "equity"

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "exchange": self.exchange,
            "assetType": self.asset_type,
        }


@dataclass(frozen=True)
class PBDataPoint:
    date: str
    value: float
    price: float | None = None
    book_value_per_share: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "date": self.date,
            "value": round(self.value, 3),
        }
        if self.price is not None:
            data["price"] = round(self.price, 2)
        if self.book_value_per_share is not None:
            data["bookValuePerShare"] = round(self.book_value_per_share, 2)
        return data


@dataclass
class PBSeries:
    symbol: str
    name: str
    provider: str
    frequency: str
    points: list[PBDataPoint] = field(default_factory=list)
    currency: str = "USD"
    notes: str | None = None

    def compute_stats(self) -> dict[str, Any]:
        if not self.points:
            return {
                "latest": None,
                "latestDate": None,
                "average": None,
                "min": None,
                "minDate": None,
                "max": None,
                "maxDate": None,
                "count": 0,
            }

        latest_pt = self.points[-1]
        min_pt = min(self.points, key=lambda p: p.value)
        max_pt = max(self.points, key=lambda p: p.value)
        avg = sum(p.value for p in self.points) / len(self.points)

        return {
            "latest": round(latest_pt.value, 2),
            "latestDate": latest_pt.date,
            "average": round(avg, 2),
            "min": round(min_pt.value, 2),
            "minDate": min_pt.date,
            "max": round(max_pt.value, 2),
            "maxDate": max_pt.date,
            "count": len(self.points),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "currency": self.currency,
            "provider": self.provider,
            "frequency": self.frequency,
            "stats": self.compute_stats(),
            "points": [p.to_dict() for p in self.points],
            "notes": self.notes,
        }


@dataclass(frozen=True)
class SourceRef:
    label: str
    url: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"label": self.label, "url": self.url}
        if self.detail:
            data["detail"] = self.detail
        return data


@dataclass(frozen=True)
class HistoricalYear:
    fiscal_year: str
    period_end: str
    bps: float | None = None
    eps: float | None = None
    dps: float | None = None
    equity: float | None = None
    shares: float | None = None
    bps_source: SourceRef | None = None
    eps_source: SourceRef | None = None
    dps_source: SourceRef | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "fiscalYear": self.fiscal_year,
            "periodEnd": self.period_end,
            "bps": round(self.bps, 2) if self.bps is not None else None,
            "eps": round(self.eps, 2) if self.eps is not None else None,
            "dps": round(self.dps, 2) if self.dps is not None else None,
            "equity": round(self.equity, 2) if self.equity is not None else None,
            "shares": round(self.shares, 2) if self.shares is not None else None,
            "bpsSource": self.bps_source.to_dict() if self.bps_source else None,
            "epsSource": self.eps_source.to_dict() if self.eps_source else None,
            "dpsSource": self.dps_source.to_dict() if self.dps_source else None,
        }


@dataclass(frozen=True)
class ForecastYear:
    fiscal_year: str
    period_end: str
    eps: float
    dps: float
    eps_low: float | None = None
    eps_high: float | None = None
    num_estimates: int | None = None
    source: str = ""
    eps_source: SourceRef | None = None
    dps_source: SourceRef | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "fiscalYear": self.fiscal_year,
            "periodEnd": self.period_end,
            "eps": round(self.eps, 2),
            "dps": round(self.dps, 2),
            "epsLow": round(self.eps_low, 2) if self.eps_low is not None else None,
            "epsHigh": round(self.eps_high, 2) if self.eps_high is not None else None,
            "numEstimates": self.num_estimates,
            "source": self.source,
            "epsSource": self.eps_source.to_dict() if self.eps_source else None,
            "dpsSource": self.dps_source.to_dict() if self.dps_source else None,
        }


@dataclass(frozen=True)
class QuarterlyEstimate:
    fiscal_end: str
    eps: float
    eps_low: float | None = None
    eps_high: float | None = None
    num_estimates: int | None = None
    source: SourceRef | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "fiscalEnd": self.fiscal_end,
            "eps": round(self.eps, 2),
            "epsLow": round(self.eps_low, 2) if self.eps_low is not None else None,
            "epsHigh": round(self.eps_high, 2) if self.eps_high is not None else None,
            "numEstimates": self.num_estimates,
            "source": self.source.to_dict() if self.source else None,
        }


@dataclass(frozen=True)
class GaapCheck:
    status: str  # "gaap_aligned" | "non_gaap_inflated" | "gaap_above_street" | "unknown"
    summary: str
    street_ttm_eps: float | None = None
    gaap_comparable_eps: float | None = None
    gaap_period_label: str = ""
    spread_per_share: float | None = None
    gaap_to_street_ratio: float | None = None
    sbc_per_share: float | None = None
    sbc_source: SourceRef | None = None
    street_source: SourceRef | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "summary": self.summary,
            "streetTtmEps": round(self.street_ttm_eps, 2) if self.street_ttm_eps is not None else None,
            "gaapComparableEps": (
                round(self.gaap_comparable_eps, 2) if self.gaap_comparable_eps is not None else None
            ),
            "gaapPeriodLabel": self.gaap_period_label,
            "spreadPerShare": (
                round(self.spread_per_share, 2) if self.spread_per_share is not None else None
            ),
            "gaapToStreetRatio": (
                round(self.gaap_to_street_ratio, 4) if self.gaap_to_street_ratio is not None else None
            ),
            "sbcPerShare": round(self.sbc_per_share, 2) if self.sbc_per_share is not None else None,
            "sbcSource": self.sbc_source.to_dict() if self.sbc_source else None,
            "streetSource": self.street_source.to_dict() if self.street_source else None,
        }


@dataclass(frozen=True)
class HistoricalTimelinePoint:
    label: str
    date: str
    price: float
    b0: float
    eps1: float
    dps1: float
    eps2: float
    dps2: float
    is_current: bool = False
    basis: str = "realized"  # "realized" | "mixed" | "forecast"

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "date": self.date,
            "price": round(self.price, 2),
            "b0": round(self.b0, 2),
            "eps1": round(self.eps1, 2),
            "dps1": round(self.dps1, 2),
            "eps2": round(self.eps2, 2),
            "dps2": round(self.dps2, 2),
            "isCurrent": self.is_current,
            "basis": self.basis,
        }


@dataclass
class ValuationInputs:
    symbol: str
    name: str
    currency: str
    provider: str
    current_price: float
    price_date: str
    anchor_bps: float
    anchor_period_end: str
    historical: list[HistoricalYear] = field(default_factory=list)
    forecasts: list[ForecastYear] = field(default_factory=list)
    quarterly_estimates: list[QuarterlyEstimate] = field(default_factory=list)
    historical_timeline: list[HistoricalTimelinePoint] = field(default_factory=list)
    latest_quarterly_bps: float | None = None
    latest_quarterly_bps_date: str | None = None
    price_source: SourceRef | None = None
    anchor_bps_source: SourceRef | None = None
    latest_quarterly_bps_source: SourceRef | None = None
    risk_free_rate: float | None = None
    risk_free_source: SourceRef | None = None
    gaap_check: GaapCheck | None = None
    notes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "currency": self.currency,
            "provider": self.provider,
            "currentPrice": round(self.current_price, 2),
            "priceDate": self.price_date,
            "priceSource": self.price_source.to_dict() if self.price_source else None,
            "anchorBps": round(self.anchor_bps, 2),
            "anchorPeriodEnd": self.anchor_period_end,
            "anchorBpsSource": self.anchor_bps_source.to_dict() if self.anchor_bps_source else None,
            "latestQuarterlyBps": (
                round(self.latest_quarterly_bps, 2)
                if self.latest_quarterly_bps is not None
                else None
            ),
            "latestQuarterlyBpsDate": self.latest_quarterly_bps_date,
            "latestQuarterlyBpsSource": (
                self.latest_quarterly_bps_source.to_dict()
                if self.latest_quarterly_bps_source
                else None
            ),
            "riskFreeRate": round(self.risk_free_rate, 4) if self.risk_free_rate is not None else None,
            "riskFreeSource": self.risk_free_source.to_dict() if self.risk_free_source else None,
            "gaapCheck": self.gaap_check.to_dict() if self.gaap_check else None,
            "historical": [h.to_dict() for h in self.historical],
            "forecasts": [f.to_dict() for f in self.forecasts],
            "quarterlyEstimates": [q.to_dict() for q in self.quarterly_estimates],
            "historicalTimeline": [pt.to_dict() for pt in self.historical_timeline],
            "notes": self.notes,
        }


class PBProvider(ABC):
    """Abstract interface every P/B data provider must implement."""

    name: str = "base"

    @abstractmethod
    def search(self, query: str, limit: int = 8) -> list[SearchResult]:
        """Search equities (and supported benchmarks) by ticker or company name."""

    @abstractmethod
    def get_sp500_pb(self, years: int = 10) -> PBSeries:
        """Return historical S&P 500 index Price-to-Book ratio series."""

    @abstractmethod
    def get_equity_pb(self, symbol: str, years: int = 10) -> PBSeries:
        """Return historical Price-to-Book ratio series for an individual equity."""

    @abstractmethod
    def get_valuation_inputs(self, symbol: str, history_years: int = 3) -> ValuationInputs:
        """Return historical BPS/EPS/DPS and forward EPS/DPS inputs for Penman valuation."""

    def get_pb(self, symbol: str, years: int = 10) -> PBSeries:
        """Unified lookup: routes S&P 500 aliases to get_sp500_pb, others to get_equity_pb."""
        normalized = (symbol or "SP500").strip().upper()
        if normalized in {"SP500", "^GSPC", "S&P500", "S&P 500", "SPX"}:
            return self.get_sp500_pb(years=years)
        return self.get_equity_pb(normalized, years=years)

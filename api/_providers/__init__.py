"""Provider registry and factory.

To add a new free data source:
1. Subclass PBProvider in api/_providers/<your_provider>.py
2. Register it in PROVIDERS below
3. Set PB_PROVIDER=<your_provider> in your environment or Vercel dashboard
"""

from __future__ import annotations

import os
from typing import Type

from .base import (
    ForecastYear,
    GaapCheck,
    HistoricalTimelinePoint,
    HistoricalYear,
    PBDataPoint,
    PBProvider,
    PBSeries,
    ProviderError,
    QuarterlyEstimate,
    RateLimitError,
    SearchResult,
    SourceRef,
    SymbolNotFoundError,
    ValuationInputs,
)
from .fmp import FmpProvider
from .penman import build_penman_report, calculate_penman_ch3
from .sec_yahoo import SecYahooProvider

PROVIDERS: dict[str, Type[PBProvider]] = {
    "sec_yahoo": SecYahooProvider,
    "fmp": FmpProvider,
}

DEFAULT_PROVIDER = "sec_yahoo"


def get_provider(name: str | None = None) -> PBProvider:
    """Instantiate the configured P/B data provider."""
    provider_name = (name or os.environ.get("PB_PROVIDER") or DEFAULT_PROVIDER).strip().lower()
    provider_cls = PROVIDERS.get(provider_name)
    if provider_cls is None:
        available = ", ".join(sorted(PROVIDERS.keys()))
        raise ProviderError(
            f"Unknown PB_PROVIDER '{provider_name}'. Available providers: {available}."
        )
    return provider_cls()


__all__ = [
    "DEFAULT_PROVIDER",
    "ForecastYear",
    "GaapCheck",
    "HistoricalTimelinePoint",
    "HistoricalYear",
    "PBDataPoint",
    "PBProvider",
    "PBSeries",
    "PROVIDERS",
    "ProviderError",
    "QuarterlyEstimate",
    "RateLimitError",
    "SearchResult",
    "SourceRef",
    "SymbolNotFoundError",
    "ValuationInputs",
    "build_penman_report",
    "calculate_penman_ch3",
    "get_provider",
]

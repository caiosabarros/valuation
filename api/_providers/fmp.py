"""Optional Financial Modeling Prep (FMP) free-tier provider demonstrating provider-agnostic swaps.

Enable by setting environment variables:
    PB_PROVIDER=fmp
    FMP_API_KEY=<your free FMP API key>
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .base import (
    PBDataPoint,
    PBProvider,
    PBSeries,
    ProviderError,
    RateLimitError,
    SearchResult,
    SymbolNotFoundError,
    ValuationInputs,
)
from .sec_yahoo import SecYahooProvider

FMP_BASE = "https://financialmodelingprep.com/stable"


class FmpProvider(PBProvider):
    """Alternative provider backed by Financial Modeling Prep's free API tier."""

    name = "fmp"

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout
        self.api_key = os.environ.get("FMP_API_KEY", "").strip()
        if not self.api_key:
            raise ProviderError("FMP_API_KEY environment variable is required when PB_PROVIDER=fmp.")

    def _get_json(self, path: str, params: dict[str, str]) -> object:
        query_params = {**params, "apikey": self.api_key}
        url = f"{FMP_BASE}{path}?{urllib.parse.urlencode(query_params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "IndicatorsPBTracker/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise RateLimitError("FMP free tier rate limit reached.") from exc
            if exc.code == 404:
                raise SymbolNotFoundError("Symbol not found on FMP.") from exc
            raise ProviderError(f"FMP returned HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"Unable to reach FMP: {exc.reason}") from exc

    def search(self, query: str, limit: int = 8) -> list[SearchResult]:
        q = (query or "").strip()
        if not q:
            return [SearchResult("SP500", "S&P 500 Index", "INDEX", "index")]

        payload = self._get_json("/search-name", {"query": q, "limit": str(limit)})
        results: list[SearchResult] = []
        if isinstance(payload, list):
            for item in payload[:limit]:
                sym = str(item.get("symbol", "")).upper()
                name = str(item.get("name", sym))
                exch = str(item.get("exchangeShortName") or item.get("exchange") or "")
                if sym:
                    results.append(SearchResult(symbol=sym, name=name, exchange=exch))
        return results

    def get_sp500_pb(self, years: int = 10) -> PBSeries:
        # FMP's free tier does not include historical aggregate S&P 500 P/B;
        # delegate benchmark series cleanly to the free public S&P 500 source.
        series = SecYahooProvider(timeout=self.timeout).get_sp500_pb(years=years)
        series.provider = self.name
        return series

    def get_equity_pb(self, symbol: str, years: int = 10) -> PBSeries:
        sym = symbol.strip().upper()
        payload = self._get_json("/ratios", {"symbol": sym, "period": "quarter", "limit": str(years * 4 + 4)})
        if not isinstance(payload, list) or not payload:
            raise SymbolNotFoundError(f"No P/B ratios returned by FMP for {sym}.")

        cutoff = (datetime.now(timezone.utc).date() - timedelta(days=years * 365 + 100)).isoformat()
        points: list[PBDataPoint] = []
        for row in payload:
            dt = str(row.get("date", ""))[:10]
            pb = row.get("priceToBookRatio")
            if dt >= cutoff and isinstance(pb, (int, float)) and pb > 0:
                points.append(PBDataPoint(date=dt, value=float(pb)))

        points.sort(key=lambda p: p.date)
        return PBSeries(
            symbol=sym,
            name=sym,
            currency="USD",
            provider=self.name,
            frequency="quarterly",
            points=points,
            notes="Quarterly Price-to-Book ratios from Financial Modeling Prep.",
        )

    def get_valuation_inputs(self, symbol: str, history_years: int = 3) -> ValuationInputs:
        # FMP free tier restricts analyst estimates on several endpoints; delegate cleanly
        # to the zero-key SEC + Yahoo + Nasdaq implementation while preserving provider identity.
        inputs = SecYahooProvider(timeout=self.timeout).get_valuation_inputs(
            symbol=symbol, history_years=history_years
        )
        inputs.provider = self.name
        return inputs

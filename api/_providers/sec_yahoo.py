"""Free, zero-API-key P/B data provider backed by Multpl, SEC EDGAR, and Yahoo Finance."""

from __future__ import annotations

import bisect
import gzip
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any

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

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
YAHOO_CHART_URLS = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={range_str}&interval=1wk&events=splits",
    "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range={range_str}&interval=1wk&events=splits",
)
YAHOO_SEARCH_URL = (
    "https://query1.finance.yahoo.com/v1/finance/search"
    "?q={query}&quotesCount={limit}&newsCount=0"
)
YAHOO_VALUATION_URLS = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=10y&interval=1wk&events=div,splits",
    "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?range=10y&interval=1wk&events=div,splits",
)
NASDAQ_FORECAST_URL = "https://api.nasdaq.com/api/analyst/{symbol}/earnings-forecast"
NASDAQ_SURPRISE_URL = "https://api.nasdaq.com/api/company/{symbol}/earnings-surprise"
NASDAQ_EARNINGS_PAGE_URL = "https://www.nasdaq.com/market-activity/stocks/{symbol_lower}/earnings"
YAHOO_QUOTE_PAGE_URL = "https://finance.yahoo.com/quote/{symbol}/"
YAHOO_DIVIDENDS_PAGE_URL = "https://finance.yahoo.com/quote/{symbol}/history/?filter=div"
ISHARES_IVV_URL = "https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf"
MULTPL_SP500_PB_URL = "https://www.multpl.com/s-p-500-price-to-book/table/by-quarter"

VALID_SEC_FORMS = {"10-K", "10-Q", "20-F", "10-K/A", "10-Q/A", "20-F/A"}

# Official S&P Dow Jones Indices historical S&P 500 Book Value Per Share anchors.
# Paired with live Yahoo Finance ^GSPC prices and live BlackRock iShares IVV P/B
# to produce a smooth, always-current weekly S&P 500 P/B history without paid APIs.
SP500_HISTORICAL_BVPS: list[tuple[date, float]] = [
    (date(2010, 12, 31), 618.00),
    (date(2011, 12, 31), 650.00),
    (date(2012, 12, 31), 680.00),
    (date(2013, 12, 31), 715.84),
    (date(2014, 12, 31), 726.96),
    (date(2015, 12, 31), 740.29),
    (date(2016, 12, 31), 771.74),
    (date(2017, 12, 31), 829.41),
    (date(2018, 12, 31), 851.62),
    (date(2019, 12, 31), 914.49),
    (date(2020, 12, 31), 927.52),
    (date(2021, 12, 31), 1008.02),
    (date(2022, 12, 31), 1024.56),
    (date(2023, 12, 31), 1106.21),
    (date(2024, 12, 31), 1178.57),
    (date(2025, 3, 31), 1197.11),
    (date(2025, 6, 30), 1238.93),
    (date(2025, 9, 30), 1270.32),
]

DEFAULT_SEC_USER_AGENT = "IndicatorsPBTracker support@indicators-app.org"
YAHOO_USER_AGENT = "Mozilla/5.0"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


class _TTLCache:
    """Minimal in-memory TTL cache safe for serverless warm invocations."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        entry = self._store.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        self._store[key] = (time.monotonic() + ttl_seconds, value)


_CACHE = _TTLCache()


class _MultplTableParser(HTMLParser):
    """Extracts (date_text, value_text) rows from Multpl's #datatable HTML table."""

    def __init__(self) -> None:
        super().__init__()
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._current_row: list[str] = []
        self._current_cell: list[str] = []
        self.rows: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        if tag == "table" and attrs_dict.get("id") == "datatable":
            self._in_table = True
        elif self._in_table and tag == "tr":
            self._in_row = True
            self._current_row = []
        elif self._in_row and tag == "td":
            self._in_cell = True
            self._current_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._in_table:
            self._in_table = False
        elif tag == "tr" and self._in_row:
            self._in_row = False
            if len(self._current_row) >= 2:
                self.rows.append((self._current_row[0], self._current_row[1]))
        elif tag == "td" and self._in_cell:
            self._in_cell = False
            self._current_row.append("".join(self._current_cell).strip())

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._current_cell.append(data)


def parse_ishares_pb_html(html: str) -> tuple[date | None, float | None]:
    """Extract live P/B ratio and as-of date from BlackRock iShares IVV product HTML."""
    pb_match = re.search(
        r'webqc-datapoint="fundamentalsAndRisk-priceBook">\s*([0-9]+(?:\.[0-9]+)?)\s*<',
        html,
    )
    if not pb_match:
        pb_match = re.search(
            r'priceBook&quot;:\{[^}]{0,220}formattedValue&quot;:&quot;([0-9]+(?:\.[0-9]+)?)&quot;',
            html,
        )
    if not pb_match:
        return None, None

    pb_val = float(pb_match.group(1))
    if pb_val <= 0:
        return None, None

    as_of_dt: date | None = None
    date_match = re.search(r"priceBook&quot;:\{[^}]{0,300}asOfDate&quot;:(\d{8})", html)
    if date_match:
        raw_ymd = date_match.group(1)
        try:
            as_of_dt = date(int(raw_ymd[:4]), int(raw_ymd[4:6]), int(raw_ymd[6:8]))
        except ValueError:
            as_of_dt = None

    return as_of_dt, pb_val


def interpolate_bvps(target: date, anchors: list[tuple[date, float]]) -> float:
    """Linearly interpolate book value per share between sorted (date, bvps) anchors."""
    if target <= anchors[0][0]:
        return anchors[0][1]
    if target >= anchors[-1][0]:
        return anchors[-1][1]

    dates = [d for d, _ in anchors]
    idx = bisect.bisect_right(dates, target)
    d0, v0 = anchors[idx - 1]
    d1, v1 = anchors[idx]
    span = (d1 - d0).days
    if span <= 0:
        return v1
    weight = (target - d0).days / span
    return v0 + (v1 - v0) * weight


def parse_multpl_pb_html(html: str, years: int = 10, today: date | None = None) -> list[PBDataPoint]:
    """Parse Multpl quarterly S&P 500 P/B HTML table into sorted PBDataPoint list."""
    parser = _MultplTableParser()
    parser.feed(html)

    parsed: list[tuple[date, float]] = []
    num_re = re.compile(r"-?\d+(?:\.\d+)?")

    for date_text, value_text in parser.rows:
        cleaned_date = " ".join(date_text.split())
        dt: date | None = None
        for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(cleaned_date, fmt).date()
                break
            except ValueError:
                continue
        if dt is None:
            continue

        match = num_re.search(value_text.replace(",", ""))
        if not match:
            continue
        val = float(match.group(0))
        if val <= 0:
            continue
        parsed.append((dt, val))

    if not parsed:
        return []

    parsed.sort(key=lambda item: item[0])

    # Deduplicate by date, keeping last entry
    deduped: dict[date, float] = {}
    for dt, val in parsed:
        deduped[dt] = val

    ref_today = today or datetime.now(timezone.utc).date()
    cutoff = ref_today - timedelta(days=years * 365 + 100)

    points = [
        PBDataPoint(date=dt.isoformat(), value=val)
        for dt, val in sorted(deduped.items())
        if dt >= cutoff
    ]
    return points


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _split_multiplier_after(filed_date: date, splits: list[tuple[date, float]]) -> float:
    """Cumulative split factor for all splits occurring strictly after filed_date."""
    factor = 1.0
    for split_date, ratio in splits:
        if split_date > filed_date and ratio > 0:
            factor *= ratio
    return factor


def build_sec_filing_url(cik: str, accn: str | None) -> str:
    """Build a direct SEC EDGAR filing index URL from CIK and accession number."""
    cik_digits = "".join(ch for ch in str(cik or "") if ch.isdigit())
    cik_int = str(int(cik_digits)) if cik_digits else ""
    cleaned_accn = (accn or "").strip()
    if cik_int and cleaned_accn:
        accn_nodash = cleaned_accn.replace("-", "")
        return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accn_nodash}/{cleaned_accn}-index.htm"
    if cik_digits:
        return f"https://www.sec.gov/edgar/browse/?CIK={cik_digits.zfill(10)}"
    return "https://www.sec.gov/edgar/searchedgar/companysearch"


def _fmt_compact(val: float, prefix: str = "") -> str:
    abs_val = abs(val)
    sign = "-" if val < 0 else ""
    if abs_val >= 1_000_000_000:
        return f"{sign}{prefix}{abs_val / 1_000_000_000:.2f}B"
    if abs_val >= 1_000_000:
        return f"{sign}{prefix}{abs_val / 1_000_000:.2f}M"
    if abs_val >= 1_000:
        return f"{sign}{prefix}{abs_val / 1_000:.2f}K"
    return f"{sign}{prefix}{abs_val:.2f}"


def _extract_instant_usd_facts_meta(
    us_gaap: dict[str, Any], tag: str
) -> dict[date, tuple[date, float, str, str]]:
    """Return {end_date: (filed_date, usd_value, form, accn)} keeping the latest filing per end_date."""
    units = us_gaap.get(tag, {}).get("units", {})
    items = units.get("USD", [])
    by_end: dict[date, tuple[date, float, str, str]] = {}

    for item in items:
        form = str(item.get("form") or "")
        if form not in VALID_SEC_FORMS:
            continue
        if item.get("start") is not None:
            continue
        end_dt = _parse_iso_date(item.get("end"))
        filed_dt = _parse_iso_date(item.get("filed"))
        val = item.get("val")
        if end_dt is None or filed_dt is None or not isinstance(val, (int, float)):
            continue
        accn = str(item.get("accn") or "")
        existing = by_end.get(end_dt)
        if existing is None or filed_dt >= existing[0]:
            by_end[end_dt] = (filed_dt, float(val), form, accn)

    return by_end


def _extract_instant_usd_facts(
    us_gaap: dict[str, Any], tag: str
) -> dict[date, tuple[date, float]]:
    """Return {end_date: (filed_date, usd_value)} keeping the latest filing per end_date."""
    return {
        end_dt: (filed_dt, val)
        for end_dt, (filed_dt, val, _, _) in _extract_instant_usd_facts_meta(us_gaap, tag).items()
    }


def _extract_shares_series(
    facts_root: dict[str, Any],
    splits: list[tuple[date, float]],
) -> tuple[dict[date, float], dict[date, float], dict[date, float]]:
    """Extract split-adjusted share counts from Common, WeightedAverageBasic, and DEI cover facts."""
    us_gaap = facts_root.get("us-gaap", {})
    dei = facts_root.get("dei", {})

    def collect_instant_shares(namespace: dict[str, Any], tag: str) -> dict[date, float]:
        items = namespace.get(tag, {}).get("units", {}).get("shares", [])
        raw: dict[date, tuple[date, float]] = {}
        for item in items:
            if item.get("form") not in VALID_SEC_FORMS:
                continue
            if item.get("start") is not None:
                continue
            end_dt = _parse_iso_date(item.get("end"))
            filed_dt = _parse_iso_date(item.get("filed"))
            val = item.get("val")
            if end_dt is None or filed_dt is None or not isinstance(val, (int, float)) or val <= 0:
                continue
            existing = raw.get(end_dt)
            if existing is None or filed_dt >= existing[0]:
                raw[end_dt] = (filed_dt, float(val))
        return {
            end_dt: val * _split_multiplier_after(filed_dt, splits)
            for end_dt, (filed_dt, val) in raw.items()
        }

    def collect_weighted_avg_shares() -> dict[date, float]:
        items = (
            us_gaap.get("WeightedAverageNumberOfSharesOutstandingBasic", {})
            .get("units", {})
            .get("shares", [])
        )
        # Prefer shorter quarterly windows (~90d) over YTD/annual when sharing an end date
        raw: dict[date, tuple[int, date, float]] = {}
        for item in items:
            if item.get("form") not in VALID_SEC_FORMS:
                continue
            start_dt = _parse_iso_date(item.get("start"))
            end_dt = _parse_iso_date(item.get("end"))
            filed_dt = _parse_iso_date(item.get("filed"))
            val = item.get("val")
            if (
                start_dt is None
                or end_dt is None
                or filed_dt is None
                or not isinstance(val, (int, float))
                or val <= 0
            ):
                continue
            duration = (end_dt - start_dt).days
            if duration < 45 or duration > 400:
                continue
            # Rank: quarterly (<=115d) = 0, annual/YTD = 1
            rank = 0 if duration <= 115 else 1
            existing = raw.get(end_dt)
            if existing is None or (rank < existing[0]) or (rank == existing[0] and filed_dt >= existing[1]):
                raw[end_dt] = (rank, filed_dt, float(val))
        return {
            end_dt: val * _split_multiplier_after(filed_dt, splits)
            for end_dt, (_, filed_dt, val) in raw.items()
        }

    common = collect_instant_shares(us_gaap, "CommonStockSharesOutstanding")
    weighted = collect_weighted_avg_shares()
    dei_shares = collect_instant_shares(dei, "EntityCommonStockSharesOutstanding")
    return common, weighted, dei_shares


def build_bvps_records(
    company_facts: dict[str, Any],
    splits: list[tuple[date, float]],
    cik: str = "",
) -> list[dict[str, Any]]:
    """Compute sorted BVPS records with raw equity, split-adjusted shares, and SEC SourceRef."""
    facts_root = company_facts.get("facts", {})
    us_gaap = facts_root.get("us-gaap", {})

    # Merge equity tags in priority order: {end_dt: (val, filed_dt, form, accn, tag)}
    equity_by_end: dict[date, tuple[float, date, str, str, str]] = {}
    for tag in (
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        "PartnersCapital",
    ):
        extracted = _extract_instant_usd_facts_meta(us_gaap, tag)
        for end_dt, (filed_dt, val, form, accn) in extracted.items():
            if end_dt not in equity_by_end:
                equity_by_end[end_dt] = (val, filed_dt, form, accn, tag)

    # Fallback: Assets - Liabilities when explicit equity tag is absent for a date
    assets = _extract_instant_usd_facts_meta(us_gaap, "Assets")
    liabilities = _extract_instant_usd_facts_meta(us_gaap, "Liabilities")
    for end_dt, (a_filed, a_val, a_form, a_accn) in assets.items():
        if end_dt not in equity_by_end and end_dt in liabilities:
            l_val = liabilities[end_dt][1]
            equity_by_end[end_dt] = (a_val - l_val, a_filed, a_form, a_accn, "Assets-Liabilities")

    if not equity_by_end:
        return []

    common_shares, weighted_shares, dei_shares = _extract_shares_series(facts_root, splits)
    dei_dates = sorted(dei_shares.keys())

    def find_nearby_dei(target: date) -> float | None:
        if not dei_dates:
            return None
        idx = bisect.bisect_left(dei_dates, target)
        best: tuple[int, float] | None = None
        for candidate_idx in (idx - 1, idx, idx + 1):
            if 0 <= candidate_idx < len(dei_dates):
                cand_dt = dei_dates[candidate_idx]
                gap = abs((cand_dt - target).days)
                if gap <= 45 and (best is None or gap < best[0]):
                    best = (gap, dei_shares[cand_dt])
        return best[1] if best else None

    records: list[dict[str, Any]] = []
    for end_dt in sorted(equity_by_end.keys()):
        equity, filed_dt, form, accn, eq_tag = equity_by_end[end_dt]
        c_sh = common_shares.get(end_dt)
        w_sh = weighted_shares.get(end_dt)
        d_sh = find_nearby_dei(end_dt)

        shares: float | None = None
        share_tag = ""
        if c_sh and w_sh:
            ratio = c_sh / w_sh
            if 0.75 <= ratio <= 1.35:
                shares = c_sh
                share_tag = "CommonStockSharesOutstanding"
            else:
                shares = w_sh
                share_tag = "WeightedAverageSharesBasic"
        elif c_sh:
            shares = c_sh
            share_tag = "CommonStockSharesOutstanding"
        elif w_sh:
            shares = w_sh
            share_tag = "WeightedAverageSharesBasic"
        elif d_sh:
            shares = d_sh
            share_tag = "EntityCommonStockSharesOutstanding"

        if shares and shares > 0:
            src = SourceRef(
                label=f"SEC {form} ({filed_dt.isoformat()})",
                url=build_sec_filing_url(cik, accn),
                detail=(
                    f"Equity {_fmt_compact(equity, '$')} / {_fmt_compact(shares)} adj. shares "
                    f"({eq_tag}, {share_tag})"
                ),
            )
            records.append(
                {
                    "date": end_dt,
                    "bvps": equity / shares,
                    "equity": equity,
                    "shares": shares,
                    "source": src,
                }
            )

    return records


def build_bvps_timeline(
    company_facts: dict[str, Any],
    splits: list[tuple[date, float]],
) -> list[tuple[date, float]]:
    """Compute sorted (balance_sheet_date, split_adjusted_bvps) from SEC XBRL companyfacts."""
    return [(rec["date"], rec["bvps"]) for rec in build_bvps_records(company_facts, splits)]


def extract_annual_eps_records(
    company_facts: dict[str, Any],
    splits: list[tuple[date, float]],
    cik: str = "",
) -> dict[date, tuple[float, SourceRef]]:
    """Extract split-adjusted annual diluted (fallback basic) EPS + SEC SourceRef."""
    us_gaap = company_facts.get("facts", {}).get("us-gaap", {})
    annual_forms = {"10-K", "20-F", "10-K/A", "20-F/A"}

    def collect_tag(tag: str) -> dict[date, tuple[float, SourceRef]]:
        units = us_gaap.get(tag, {}).get("units", {})
        items = units.get("USD/shares", [])
        raw: dict[date, tuple[date, float, str, str]] = {}
        for item in items:
            form = str(item.get("form") or "")
            if form not in annual_forms:
                continue
            start_dt = _parse_iso_date(item.get("start"))
            end_dt = _parse_iso_date(item.get("end"))
            filed_dt = _parse_iso_date(item.get("filed"))
            val = item.get("val")
            if (
                start_dt is None
                or end_dt is None
                or filed_dt is None
                or not isinstance(val, (int, float))
            ):
                continue
            duration = (end_dt - start_dt).days
            if duration < 300 or duration > 400:
                continue
            accn = str(item.get("accn") or "")
            existing = raw.get(end_dt)
            if existing is None or filed_dt >= existing[0]:
                raw[end_dt] = (filed_dt, float(val), form, accn)

        out: dict[date, tuple[float, SourceRef]] = {}
        for end_dt, (filed_dt, val, form, accn) in raw.items():
            mult = _split_multiplier_after(filed_dt, splits)
            adj_val = val / mult
            detail = f"us-gaap:{tag}"
            if abs(mult - 1.0) > 0.001:
                detail += f" (reported ${val:.2f} adjusted by {mult:.2f}x split)"
            src = SourceRef(
                label=f"SEC {form} ({filed_dt.isoformat()})",
                url=build_sec_filing_url(cik, accn),
                detail=detail,
            )
            out[end_dt] = (adj_val, src)
        return out

    diluted = collect_tag("EarningsPerShareDiluted")
    basic = collect_tag("EarningsPerShareBasic")
    merged = dict(basic)
    merged.update(diluted)
    return merged


def extract_annual_eps(
    company_facts: dict[str, Any],
    splits: list[tuple[date, float]],
) -> dict[date, float]:
    """Extract split-adjusted annual diluted (fallback basic) EPS from SEC 10-K/20-F filings."""
    return {dt: val for dt, (val, _) in extract_annual_eps_records(company_facts, splits).items()}


def extract_ttm_gaap_eps(
    company_facts: dict[str, Any],
    splits: list[tuple[date, float]],
    target_end: date,
    annual_eps_records: dict[date, tuple[float, SourceRef]],
) -> tuple[float | None, str]:
    """Return SEC GAAP diluted EPS matching target_end (exact 10-K or 10-K + YTD_curr - YTD_prior)."""
    if not annual_eps_records:
        return None, ""

    # 1. If target_end matches a 10-K fiscal year-end within +-45 days, use that exact 10-K EPS
    for fy_end, (val, _) in sorted(annual_eps_records.items(), reverse=True):
        if abs((target_end - fy_end).days) <= 45:
            return val, f"FY{fy_end.year} 10-K"

    # 2. Otherwise compute TTM = latest_10K_prior_to_target + YTD_curr - YTD_prior
    prior_fys = [d for d in sorted(annual_eps_records.keys()) if d < target_end]
    if not prior_fys:
        return None, ""
    base_fy_end = prior_fys[-1]
    base_fy_eps = annual_eps_records[base_fy_end][0]

    us_gaap = company_facts.get("facts", {}).get("us-gaap", {})
    for tag in ("EarningsPerShareDiluted", "EarningsPerShareBasic"):
        items = us_gaap.get(tag, {}).get("units", {}).get("USD/shares", [])
        ytd_curr: tuple[date, int, float] | None = None
        for item in items:
            if item.get("form") not in {"10-Q", "10-Q/A"}:
                continue
            start_dt = _parse_iso_date(item.get("start"))
            end_dt = _parse_iso_date(item.get("end"))
            filed_dt = _parse_iso_date(item.get("filed"))
            val = item.get("val")
            if not (start_dt and end_dt and filed_dt and isinstance(val, (int, float))):
                continue
            if abs((end_dt - target_end).days) > 40:
                continue
            # Must start right after base_fy_end (YTD window)
            if not (-10 <= (start_dt - base_fy_end).days <= 15):
                continue
            dur = (end_dt - start_dt).days
            if dur < 60 or dur > 310:
                continue
            adj = float(val) / _split_multiplier_after(filed_dt, splits)
            if ytd_curr is None or filed_dt >= ytd_curr[0]:
                ytd_curr = (filed_dt, dur, adj)

        if ytd_curr is None:
            continue

        # Find prior-year matching YTD window (end_dt ~ 1 year before target_end, similar duration)
        target_dur = ytd_curr[1]
        prior_target_end = target_end - timedelta(days=365)
        ytd_prior: tuple[date, float] | None = None
        for item in items:
            if item.get("form") not in {"10-Q", "10-Q/A"}:
                continue
            start_dt = _parse_iso_date(item.get("start"))
            end_dt = _parse_iso_date(item.get("end"))
            filed_dt = _parse_iso_date(item.get("filed"))
            val = item.get("val")
            if not (start_dt and end_dt and filed_dt and isinstance(val, (int, float))):
                continue
            if abs((end_dt - prior_target_end).days) > 40:
                continue
            dur = (end_dt - start_dt).days
            if abs(dur - target_dur) > 20:
                continue
            adj = float(val) / _split_multiplier_after(filed_dt, splits)
            if ytd_prior is None or filed_dt >= ytd_prior[0]:
                ytd_prior = (filed_dt, adj)

        if ytd_prior is not None:
            ttm_eps = base_fy_eps + ytd_curr[2] - ytd_prior[1]
            return ttm_eps, f"TTM thru {target_end.strftime('%b %Y')} (SEC)"

    # Fallback to latest annual 10-K if quarterly YTD match wasn't tagged
    latest_fy = max(annual_eps_records.keys())
    return annual_eps_records[latest_fy][0], f"FY{latest_fy.year} 10-K"


def extract_latest_sbc_per_share(
    company_facts: dict[str, Any],
    splits: list[tuple[date, float]],
    cik: str = "",
) -> tuple[float | None, SourceRef | None]:
    """Extract trailing annual after-tax Stock-Based Compensation per diluted share from 10-K."""
    us_gaap = company_facts.get("facts", {}).get("us-gaap", {})
    annual_forms = {"10-K", "20-F", "10-K/A", "20-F/A"}

    def latest_annual_usd(tags: tuple[str, ...]) -> tuple[date, date, float, str, str, str] | None:
        best: tuple[date, date, float, str, str, str] | None = None
        for tag in tags:
            items = us_gaap.get(tag, {}).get("units", {}).get("USD", [])
            for item in items:
                form = str(item.get("form") or "")
                if form not in annual_forms:
                    continue
                start_dt = _parse_iso_date(item.get("start"))
                end_dt = _parse_iso_date(item.get("end"))
                filed_dt = _parse_iso_date(item.get("filed"))
                val = item.get("val")
                if not (start_dt and end_dt and filed_dt and isinstance(val, (int, float))):
                    continue
                dur = (end_dt - start_dt).days
                if dur < 300 or dur > 400:
                    continue
                accn = str(item.get("accn") or "")
                cand = (end_dt, filed_dt, float(val), form, accn, tag)
                if best is None or cand[0] > best[0] or (cand[0] == best[0] and cand[1] >= best[1]):
                    best = cand
            if best is not None:
                return best
        return None

    sbc_rec = latest_annual_usd(("ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"))
    if sbc_rec is None or sbc_rec[2] <= 0:
        return None, None

    sbc_end, sbc_filed, sbc_usd, sbc_form, sbc_accn, sbc_tag = sbc_rec

    # Diluted (fallback basic) shares for the matching fiscal year
    shares: float | None = None
    for share_tag in (
        "WeightedAverageNumberOfDilutedSharesOutstanding",
        "WeightedAverageNumberOfSharesOutstandingBasic",
    ):
        items = us_gaap.get(share_tag, {}).get("units", {}).get("shares", [])
        best_sh: tuple[date, float] | None = None
        for item in items:
            if item.get("form") not in annual_forms:
                continue
            start_dt = _parse_iso_date(item.get("start"))
            end_dt = _parse_iso_date(item.get("end"))
            filed_dt = _parse_iso_date(item.get("filed"))
            val = item.get("val")
            if not (start_dt and end_dt and filed_dt and isinstance(val, (int, float)) and val > 0):
                continue
            dur = (end_dt - start_dt).days
            if dur < 300 or dur > 400 or abs((end_dt - sbc_end).days) > 15:
                continue
            adj_sh = float(val) * _split_multiplier_after(filed_dt, splits)
            if best_sh is None or filed_dt >= best_sh[0]:
                best_sh = (filed_dt, adj_sh)
        if best_sh:
            shares = best_sh[1]
            break

    if not shares or shares <= 0:
        return None, None

    # Estimate effective tax rate from same fiscal year (clamped 0%..35%, default 21%)
    tax_rate = 0.21
    tax_rec = latest_annual_usd(("IncomeTaxExpenseBenefit",))
    pretax_rec = latest_annual_usd(
        ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",)
    )
    if (
        tax_rec
        and pretax_rec
        and abs((tax_rec[0] - sbc_end).days) <= 15
        and abs((pretax_rec[0] - sbc_end).days) <= 15
        and pretax_rec[2] > 0
    ):
        raw_rate = tax_rec[2] / pretax_rec[2]
        if 0.0 <= raw_rate <= 0.40:
            tax_rate = min(0.35, raw_rate)

    pretax_per_sh = sbc_usd / shares
    after_tax_per_sh = pretax_per_sh * (1.0 - tax_rate)
    src = SourceRef(
        label=f"SEC {sbc_form} ({sbc_filed.isoformat()})",
        url=build_sec_filing_url(cik, sbc_accn),
        detail=(
            f"SBC {_fmt_compact(sbc_usd, '$')} / {_fmt_compact(shares)} diluted shares = "
            f"${pretax_per_sh:.2f} pre-tax (~${after_tax_per_sh:.2f} after {tax_rate * 100:.0f}% tax; {sbc_tag})"
        ),
    )
    return after_tax_per_sh, src


def build_gaap_check(
    street_ttm_eps: float | None,
    gaap_comparable_eps: float | None,
    gaap_period_label: str,
    sbc_per_share: float | None,
    sbc_source: SourceRef | None,
    street_source: SourceRef | None,
) -> GaapCheck:
    """Classify Street consensus vs. SEC GAAP earnings alignment."""
    if street_ttm_eps is not None and gaap_comparable_eps is not None and abs(street_ttm_eps) > 0.05:
        spread = gaap_comparable_eps - street_ttm_eps
        ratio = gaap_comparable_eps / street_ttm_eps
        pct_diff = spread / abs(street_ttm_eps)

        if pct_diff < -0.05:
            haircut_pct = abs(pct_diff) * 100.0
            return GaapCheck(
                status="non_gaap_inflated",
                summary=(
                    f"Street consensus tracks Non-GAAP EPS: trailing 4Q Street actual (${street_ttm_eps:.2f}) "
                    f"is ${abs(spread):.2f}/sh (+{haircut_pct:.1f}%) above SEC GAAP (${gaap_comparable_eps:.2f}, "
                    f"{gaap_period_label}). Penman clean surplus requires GAAP earnings."
                ),
                street_ttm_eps=street_ttm_eps,
                gaap_comparable_eps=gaap_comparable_eps,
                gaap_period_label=gaap_period_label,
                spread_per_share=spread,
                gaap_to_street_ratio=ratio,
                sbc_per_share=sbc_per_share,
                sbc_source=sbc_source,
                street_source=street_source,
            )
        if pct_diff > 0.05:
            return GaapCheck(
                status="gaap_above_street",
                summary=(
                    f"Trailing SEC GAAP EPS (${gaap_comparable_eps:.2f}, {gaap_period_label}) exceeded "
                    f"Street actual (${street_ttm_eps:.2f}) by +${spread:.2f}/sh (+{pct_diff * 100:.1f}%), "
                    "indicating likely non-recurring GAAP gains; check 10-K footnotes before extrapolating."
                ),
                street_ttm_eps=street_ttm_eps,
                gaap_comparable_eps=gaap_comparable_eps,
                gaap_period_label=gaap_period_label,
                spread_per_share=spread,
                gaap_to_street_ratio=ratio,
                sbc_per_share=sbc_per_share,
                sbc_source=sbc_source,
                street_source=street_source,
            )
        return GaapCheck(
            status="gaap_aligned",
            summary=(
                f"Street actual EPS (${street_ttm_eps:.2f}) closely matches SEC GAAP "
                f"(${gaap_comparable_eps:.2f}, {gaap_period_label}; diff {pct_diff * 100:+.1f}%). "
                "Forward consensus appears broadly GAAP-aligned."
            ),
            street_ttm_eps=street_ttm_eps,
            gaap_comparable_eps=gaap_comparable_eps,
            gaap_period_label=gaap_period_label,
            spread_per_share=spread,
            gaap_to_street_ratio=ratio,
            sbc_per_share=sbc_per_share,
            sbc_source=sbc_source,
            street_source=street_source,
        )

    return GaapCheck(
        status="unknown",
        summary=(
            "Historical Street actual EPS unavailable for automated GAAP comparison; "
            "verify whether analyst forecasts are GAAP or Non-GAAP."
        ),
        street_ttm_eps=street_ttm_eps,
        gaap_comparable_eps=gaap_comparable_eps,
        gaap_period_label=gaap_period_label,
        sbc_per_share=sbc_per_share,
        sbc_source=sbc_source,
        street_source=street_source,
    )


def nasdaq_symbol_candidates(symbol: str) -> list[str]:
    """Return ordered Nasdaq ticker candidates (Nasdaq uses dots like MOG.A, SEC uses MOG-A)."""
    sym = symbol.strip().upper()
    if "-" in sym:
        return [sym.replace("-", "."), sym]
    if "." in sym:
        return [sym, sym.replace(".", "-")]
    return [sym]


def _parse_fiscal_month_year(label: str) -> date | None:
    """Parse Nasdaq forecast fiscalEnd labels like 'Sep 2027' into approximate month-end dates."""
    cleaned = " ".join((label or "").strip().split())
    for fmt in ("%b %Y", "%B %Y"):
        try:
            dt = datetime.strptime(cleaned, fmt).date()
            # Move to last day of month
            next_month = dt.replace(day=28) + timedelta(days=4)
            return next_month - timedelta(days=next_month.day)
        except ValueError:
            continue
    return None


def estimate_forward_dps(
    dividends: list[tuple[date, float]],
    historical_annual_dps: list[float],
    today: date | None = None,
) -> tuple[float, float]:
    """Estimate indicated forward Year 1 and Year 2 DPS from Yahoo split-adjusted dividends."""
    ref_today = today or datetime.now(timezone.utc).date()
    cutoff = ref_today - timedelta(days=395)
    recent = [(d, amt) for d, amt in sorted(dividends, key=lambda x: x[0]) if d >= cutoff and amt > 0]
    if not recent:
        return 0.0, 0.0

    # Trailing 12-month sum (365-day window from latest dividend date)
    latest_dt, latest_amt = recent[-1]
    ttm_cutoff = latest_dt - timedelta(days=360)
    ttm_divs = [(d, amt) for d, amt in recent if d >= ttm_cutoff]
    ttm_sum = sum(amt for _, amt in ttm_divs)
    count = len(ttm_divs)

    if count in (1, 2, 4, 12):
        indicated = latest_amt * count
        # Guard against one-off special dividends skewing the annualized rate
        dps1 = indicated if (ttm_sum > 0 and abs(indicated - ttm_sum) / ttm_sum <= 0.35) else ttm_sum
    else:
        dps1 = ttm_sum

    # Estimate conservative Year 2 DPS growth from recent annual DPS trend (clamped 0%..10%)
    non_zero = [v for v in historical_annual_dps if v > 0]
    growth = 0.0
    if len(non_zero) >= 2 and non_zero[-2] > 0:
        raw_g = (non_zero[-1] - non_zero[-2]) / non_zero[-2]
        growth = max(0.0, min(0.10, raw_g))

    dps2 = dps1 * (1.0 + growth)
    return round(dps1, 2), round(dps2, 2)


def compute_pb_series(
    prices: list[tuple[date, float]],
    bvps_timeline: list[tuple[date, float]],
    years: int = 10,
    today: date | None = None,
) -> tuple[list[PBDataPoint], int]:
    """Match weekly prices to most recent prior quarterly BVPS; return (points, negative_bvps_count)."""
    if not prices or not bvps_timeline:
        return [], 0

    bvps_sorted = sorted(bvps_timeline, key=lambda x: x[0])
    bvps_dates = [d for d, _ in bvps_sorted]

    ref_today = today or datetime.now(timezone.utc).date()
    cutoff = ref_today - timedelta(days=years * 365 + 7)

    points: list[PBDataPoint] = []
    negative_bvps_count = 0

    for price_dt, close in sorted(prices, key=lambda x: x[0]):
        if price_dt < cutoff or close <= 0:
            continue
        idx = bisect.bisect_right(bvps_dates, price_dt) - 1
        if idx < 0:
            continue
        bs_dt, bvps = bvps_sorted[idx]
        if (price_dt - bs_dt).days > 430:
            continue
        if bvps <= 0:
            negative_bvps_count += 1
            continue
        pb = close / bvps
        if 0 < pb < 5000:
            points.append(
                PBDataPoint(
                    date=price_dt.isoformat(),
                    value=pb,
                    price=close,
                    book_value_per_share=bvps,
                )
            )

    return points, negative_bvps_count


class SecYahooProvider(PBProvider):
    """Default zero-key free provider using Multpl (S&P 500) + SEC EDGAR & Yahoo Finance (equities)."""

    name = "sec_yahoo"

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout
        self.sec_user_agent = os.environ.get("SEC_USER_AGENT", DEFAULT_SEC_USER_AGENT)

    def _http_get(self, url: str, user_agent: str) -> bytes:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": user_agent,
                "Accept": "*/*",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise SymbolNotFoundError(f"Resource not found at upstream provider ({exc.code}).") from exc
            if exc.code == 429:
                raise RateLimitError("Upstream free data provider rate-limited this request. Try again shortly.") from exc
            raise ProviderError(f"Upstream provider returned HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"Unable to reach upstream data provider: {exc.reason}") from exc
        except TimeoutError as exc:
            raise ProviderError("Upstream data provider request timed out.") from exc

    def _get_sec_tickers(self) -> list[dict[str, Any]]:
        cached = _CACHE.get("sec_tickers")
        if cached is not None:
            return cached

        raw = self._http_get(SEC_TICKERS_URL, self.sec_user_agent)
        payload = json.loads(raw.decode("utf-8"))
        entries: list[dict[str, Any]] = []
        for item in payload.values():
            ticker = str(item.get("ticker", "")).upper().strip()
            title = str(item.get("title", "")).strip()
            cik = str(item.get("cik_str", "")).zfill(10)
            if ticker and title and cik:
                entries.append({"ticker": ticker, "name": title, "cik": cik})

        _CACHE.set("sec_tickers", entries, ttl_seconds=60 * 60 * 24)
        return entries

    def _lookup_sec_company(self, symbol: str) -> dict[str, Any] | None:
        entries = self._get_sec_tickers()
        candidates = {
            symbol.upper(),
            symbol.upper().replace(".", "-"),
            symbol.upper().replace("-", "."),
        }
        for entry in entries:
            if entry["ticker"] in candidates:
                return entry
        return None

    def _fetch_yahoo_prices_and_splits(
        self, symbol: str, years: int
    ) -> tuple[list[tuple[date, float]], list[tuple[date, float]], str]:
        range_str = "10y" if years <= 10 else "max"
        yahoo_sym = urllib.parse.quote(symbol.replace(".", "-"))

        raw: bytes | None = None
        last_err: ProviderError | None = None
        for template in YAHOO_CHART_URLS:
            url = template.format(symbol=yahoo_sym, range_str=range_str)
            try:
                raw = self._http_get(url, YAHOO_USER_AGENT)
                break
            except RateLimitError as exc:
                last_err = exc
                continue
        if raw is None:
            raise last_err or ProviderError(f"Failed to fetch Yahoo Finance prices for {symbol}.")
        data = json.loads(raw.decode("utf-8"))

        chart = data.get("chart", {})
        if chart.get("error"):
            desc = chart["error"].get("description", "Unknown Yahoo Finance error")
            raise SymbolNotFoundError(f"No market price history found for {symbol}: {desc}")

        results = chart.get("result") or []
        if not results:
            raise SymbolNotFoundError(f"No market price history found for {symbol}.")

        res = results[0]
        meta = res.get("meta", {})
        currency = str(meta.get("currency") or "USD")
        timestamps = res.get("timestamp") or []
        closes = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []

        prices: list[tuple[date, float]] = []
        for ts, close in zip(timestamps, closes):
            if ts is None or close is None or close <= 0:
                continue
            dt = datetime.fromtimestamp(ts, tz=timezone.utc).date()
            prices.append((dt, float(close)))

        splits_raw = res.get("events", {}).get("splits") or {}
        splits: list[tuple[date, float]] = []
        for split_obj in splits_raw.values():
            ts = split_obj.get("date")
            num = split_obj.get("numerator")
            den = split_obj.get("denominator")
            if ts and num and den and float(den) > 0:
                dt = datetime.fromtimestamp(ts, tz=timezone.utc).date()
                splits.append((dt, float(num) / float(den)))

        splits.sort(key=lambda s: s[0])
        return prices, splits, currency

    def search(self, query: str, limit: int = 8) -> list[SearchResult]:
        q = (query or "").strip()
        if not q:
            return [
                SearchResult(symbol="SP500", name="S&P 500 Index", exchange="INDEX", asset_type="index"),
            ]

        q_lower = q.lower()
        q_upper = q.upper()
        results: list[SearchResult] = []

        if any(token in q_lower for token in ("s&p", "sp500", "sp 500", "gspc", "spx", "index")):
            results.append(
                SearchResult(symbol="SP500", name="S&P 500 Index", exchange="INDEX", asset_type="index")
            )

        try:
            entries = self._get_sec_tickers()
            scored: list[tuple[int, int, str, dict[str, Any]]] = []
            for entry in entries:
                ticker = entry["ticker"]
                name_lower = entry["name"].lower()

                if ticker == q_upper:
                    rank = 0
                elif ticker.startswith(q_upper):
                    rank = 1
                elif name_lower.startswith(q_lower) or f" {q_lower}" in name_lower:
                    rank = 2
                elif q_lower in name_lower:
                    rank = 3
                else:
                    continue

                scored.append((rank, len(ticker), ticker, entry))

            scored.sort(key=lambda item: (item[0], item[1], item[2]))
            for _, _, _, entry in scored[: max(0, limit - len(results))]:
                results.append(
                    SearchResult(
                        symbol=entry["ticker"],
                        name=entry["name"],
                        exchange="US (SEC)",
                        asset_type="equity",
                    )
                )
        except ProviderError:
            pass

        if len(results) < limit and not results:
            # Fallback to Yahoo Finance autocomplete
            try:
                url = YAHOO_SEARCH_URL.format(query=urllib.parse.quote(q), limit=limit)
                raw = self._http_get(url, YAHOO_USER_AGENT)
                payload = json.loads(raw.decode("utf-8"))
                for quote in payload.get("quotes", []):
                    if quote.get("quoteType") != "EQUITY":
                        continue
                    sym = str(quote.get("symbol", "")).upper()
                    name = str(quote.get("longname") or quote.get("shortname") or sym)
                    exch = str(quote.get("exchDisp") or quote.get("exchange") or "")
                    if sym:
                        results.append(SearchResult(symbol=sym, name=name, exchange=exch, asset_type="equity"))
                        if len(results) >= limit:
                            break
            except ProviderError:
                pass

        return results[:limit]

    def _fetch_live_ivv_pb(self) -> tuple[date | None, float | None]:
        try:
            html = self._http_get(ISHARES_IVV_URL, BROWSER_USER_AGENT).decode("utf-8", errors="ignore")
            return parse_ishares_pb_html(html)
        except ProviderError:
            return None, None

    def get_sp500_pb(self, years: int = 10) -> PBSeries:
        cache_key = f"pb:SP500:{years}"
        cached = _CACHE.get(cache_key)
        if cached is not None:
            return cached

        # Primary: live Yahoo Finance ^GSPC weekly prices + S&P Dow Jones historical BVPS
        # calibrated with live BlackRock iShares Core S&P 500 ETF (IVV) P/B ratio.
        try:
            prices, _, currency = self._fetch_yahoo_prices_and_splits("^GSPC", years=years)
            if prices:
                anchors = list(SP500_HISTORICAL_BVPS)
                ivv_date, ivv_pb = self._fetch_live_ivv_pb()
                latest_price_dt, latest_price = prices[-1]

                if ivv_pb and ivv_pb > 0:
                    anchor_dt = ivv_date or latest_price_dt
                    if anchor_dt > anchors[-1][0]:
                        implied_bvps = latest_price / ivv_pb
                        anchors.append((anchor_dt, implied_bvps))

                ref_today = datetime.now(timezone.utc).date()
                cutoff = ref_today - timedelta(days=years * 365 + 7)
                points: list[PBDataPoint] = []
                for dt, close in prices:
                    if dt < cutoff or close <= 0:
                        continue
                    bvps = interpolate_bvps(dt, anchors)
                    if bvps > 0:
                        points.append(
                            PBDataPoint(
                                date=dt.isoformat(),
                                value=close / bvps,
                                price=close,
                                book_value_per_share=bvps,
                            )
                        )

                if points:
                    notes = (
                        "Weekly S&P 500 index price (Yahoo Finance ^GSPC) divided by S&P Dow Jones "
                        "historical book value per share"
                    )
                    if ivv_pb:
                        notes += f", calibrated to live iShares S&P 500 (IVV) P/B ({ivv_pb:.2f}x)."
                    else:
                        notes += "."

                    series = PBSeries(
                        symbol="SP500",
                        name="S&P 500 Index",
                        currency=currency,
                        provider=self.name,
                        frequency="weekly",
                        points=points,
                        notes=notes,
                    )
                    _CACHE.set(cache_key, series, ttl_seconds=60 * 60 * 6)
                    return series
        except ProviderError:
            pass

        # Secondary fallback: Multpl quarterly table
        html = self._http_get(MULTPL_SP500_PB_URL, BROWSER_USER_AGENT).decode("utf-8", errors="replace")
        points = parse_multpl_pb_html(html, years=years)
        if not points:
            raise ProviderError("Could not load S&P 500 P/B data from upstream free sources.")

        series = PBSeries(
            symbol="SP500",
            name="S&P 500 Index",
            currency="USD",
            provider=self.name,
            frequency="quarterly",
            points=points,
            notes="Quarterly S&P 500 index Price-to-Book ratio (source: Multpl / S&P Dow Jones data).",
        )
        _CACHE.set(cache_key, series, ttl_seconds=60 * 60 * 6)
        return series

    def get_equity_pb(self, symbol: str, years: int = 10) -> PBSeries:
        sym = symbol.strip().upper()
        cache_key = f"pb:{sym}:{years}"
        cached = _CACHE.get(cache_key)
        if cached is not None:
            return cached

        company = self._lookup_sec_company(sym)
        if not company:
            raise SymbolNotFoundError(
                f"Ticker '{sym}' was not found in SEC EDGAR filings. "
                "The default free provider supports US SEC-reporting equities."
            )

        facts_url = SEC_FACTS_URL.format(cik=company["cik"])
        facts_raw = self._http_get(facts_url, self.sec_user_agent)
        company_facts = json.loads(facts_raw.decode("utf-8"))

        prices, splits, currency = self._fetch_yahoo_prices_and_splits(company["ticker"], years=years)
        bvps_timeline = build_bvps_timeline(company_facts, splits)
        if not bvps_timeline:
            raise ProviderError(
                f"No usable balance-sheet book value filings found in SEC EDGAR for {company['ticker']}."
            )

        points, neg_count = compute_pb_series(prices, bvps_timeline, years=years)

        notes = (
            "Weekly market price (Yahoo Finance) divided by split-adjusted quarterly book value "
            "per share (SEC EDGAR XBRL 10-Q/10-K filings)."
        )
        if not points and neg_count > 0:
            notes = (
                f"{company['name']} ({company['ticker']}) reported negative stockholders' equity "
                f"across the selected period, so P/B is not meaningful."
            )
        elif neg_count > 0:
            notes += f" {neg_count} week(s) with negative book value were omitted."

        series = PBSeries(
            symbol=company["ticker"],
            name=company["name"],
            currency=currency,
            provider=self.name,
            frequency="weekly",
            points=points,
            notes=notes,
        )
        _CACHE.set(cache_key, series, ttl_seconds=60 * 60)
        return series

    def _fetch_yahoo_quote_dividends_splits(
        self, symbol: str
    ) -> tuple[float, date, list[tuple[date, float]], list[tuple[date, float]], list[tuple[date, float]], str]:
        yahoo_sym = urllib.parse.quote(symbol.replace(".", "-"))
        raw: bytes | None = None
        last_err: ProviderError | None = None
        for template in YAHOO_VALUATION_URLS:
            url = template.format(symbol=yahoo_sym)
            try:
                raw = self._http_get(url, YAHOO_USER_AGENT)
                break
            except RateLimitError as exc:
                last_err = exc
                continue
        if raw is None:
            raise last_err or ProviderError(f"Failed to fetch Yahoo Finance quote for {symbol}.")

        data = json.loads(raw.decode("utf-8"))
        chart = data.get("chart", {})
        if chart.get("error"):
            desc = chart["error"].get("description", "Unknown Yahoo Finance error")
            raise SymbolNotFoundError(f"No market quote found for {symbol}: {desc}")

        results = chart.get("result") or []
        if not results:
            raise SymbolNotFoundError(f"No market quote found for {symbol}.")

        res = results[0]
        meta = res.get("meta", {})
        currency = str(meta.get("currency") or "USD")
        price = meta.get("regularMarketPrice")
        price_ts = meta.get("regularMarketTime")

        timestamps = res.get("timestamp") or []
        closes = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
        prices: list[tuple[date, float]] = []
        for ts, cl in zip(timestamps, closes):
            if ts is not None and cl is not None and cl > 0:
                dt = datetime.fromtimestamp(ts, tz=timezone.utc).date()
                prices.append((dt, float(cl)))
        prices.sort(key=lambda p: p[0])

        if price is None and prices:
            price_dt_fallback, price = prices[-1]
            price_ts = None
        else:
            price_dt_fallback = datetime.now(timezone.utc).date()

        if price is None or float(price) <= 0:
            raise ProviderError(f"Unable to determine current market price for {symbol}.")

        price_dt = (
            datetime.fromtimestamp(price_ts, tz=timezone.utc).date()
            if price_ts
            else price_dt_fallback
        )

        divs_raw = res.get("events", {}).get("dividends") or {}
        dividends: list[tuple[date, float]] = []
        for div_obj in divs_raw.values():
            ts = div_obj.get("date")
            amt = div_obj.get("amount")
            if ts and amt is not None and float(amt) >= 0:
                dt = datetime.fromtimestamp(ts, tz=timezone.utc).date()
                dividends.append((dt, float(amt)))
        dividends.sort(key=lambda d: d[0])

        splits_raw = res.get("events", {}).get("splits") or {}
        splits: list[tuple[date, float]] = []
        for split_obj in splits_raw.values():
            ts = split_obj.get("date")
            num = split_obj.get("numerator")
            den = split_obj.get("denominator")
            if ts and num and den and float(den) > 0:
                dt = datetime.fromtimestamp(ts, tz=timezone.utc).date()
                splits.append((dt, float(num) / float(den)))
        splits.sort(key=lambda s: s[0])

        return float(price), price_dt, prices, dividends, splits, currency

    def _fetch_nasdaq_json(self, url: str) -> dict[str, Any] | None:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": BROWSER_USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None

    def _fetch_nasdaq_forecasts(
        self, symbol: str
    ) -> tuple[list[dict[str, Any]], list[QuarterlyEstimate], str]:
        candidates = nasdaq_symbol_candidates(symbol)
        matched_sym = candidates[0]
        yearly_rows: list[dict[str, Any]] = []
        quarterly_rows: list[dict[str, Any]] = []

        for cand in candidates:
            url = NASDAQ_FORECAST_URL.format(symbol=urllib.parse.quote(cand))
            payload = self._fetch_nasdaq_json(url)
            if not payload:
                continue
            data = payload.get("data") or {}
            y_rows = ((data.get("yearlyForecast") or {}).get("rows")) or []
            q_rows = ((data.get("quarterlyForecast") or {}).get("rows")) or []
            if y_rows or q_rows:
                matched_sym = cand
                yearly_rows = y_rows
                quarterly_rows = q_rows
                break

        yearly_parsed: list[dict[str, Any]] = []
        for row in yearly_rows:
            eps = row.get("consensusEPSForecast")
            fiscal_end_label = str(row.get("fiscalEnd") or "").strip()
            end_dt = _parse_fiscal_month_year(fiscal_end_label)
            if end_dt is None or not isinstance(eps, (int, float)):
                continue
            yearly_parsed.append(
                {
                    "label": fiscal_end_label,
                    "end_date": end_dt,
                    "eps": float(eps),
                    "eps_low": float(row["lowEPSForecast"])
                    if isinstance(row.get("lowEPSForecast"), (int, float))
                    else None,
                    "eps_high": float(row["highEPSForecast"])
                    if isinstance(row.get("highEPSForecast"), (int, float))
                    else None,
                    "num_estimates": int(row["noOfEstimates"])
                    if isinstance(row.get("noOfEstimates"), int)
                    else None,
                }
            )

        nasdaq_page_url = NASDAQ_EARNINGS_PAGE_URL.format(
            symbol_lower=urllib.parse.quote(matched_sym.lower())
        )

        quarterly_parsed: list[QuarterlyEstimate] = []
        for row in quarterly_rows[:4]:
            eps = row.get("consensusEPSForecast")
            fiscal_end_label = str(row.get("fiscalEnd") or "").strip()
            if not fiscal_end_label or not isinstance(eps, (int, float)):
                continue
            eps_low = float(row["lowEPSForecast"]) if isinstance(row.get("lowEPSForecast"), (int, float)) else None
            eps_high = float(row["highEPSForecast"]) if isinstance(row.get("highEPSForecast"), (int, float)) else None
            num_est = int(row["noOfEstimates"]) if isinstance(row.get("noOfEstimates"), int) else None
            detail_parts = []
            if num_est:
                detail_parts.append(f"{num_est} analyst estimates")
            if eps_low is not None and eps_high is not None:
                detail_parts.append(f"range ${eps_low:.2f}–${eps_high:.2f}")
            quarterly_parsed.append(
                QuarterlyEstimate(
                    fiscal_end=fiscal_end_label,
                    eps=float(eps),
                    eps_low=eps_low,
                    eps_high=eps_high,
                    num_estimates=num_est,
                    source=SourceRef(
                        label="Nasdaq Consensus",
                        url=nasdaq_page_url,
                        detail=", ".join(detail_parts),
                    ),
                )
            )

        return yearly_parsed, quarterly_parsed, matched_sym

    def _fetch_risk_free_rate(self) -> tuple[float | None, SourceRef | None]:
        """Fetch live 10-Year US Treasury Yield (^TNX) from Yahoo Finance as a benchmark for r."""
        cached = _CACHE.get("macro:tnx")
        if cached is not None:
            return cached

        for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
            url = f"https://{host}/v8/finance/chart/%5ETNX?range=5d&interval=1d"
            try:
                raw = self._http_get(url, YAHOO_USER_AGENT)
                data = json.loads(raw.decode("utf-8"))
                results = (data.get("chart") or {}).get("result") or []
                if not results:
                    continue
                meta = results[0].get("meta") or {}
                yield_pct = meta.get("regularMarketPrice")
                if isinstance(yield_pct, (int, float)) and 0.1 < float(yield_pct) < 25.0:
                    rf = float(yield_pct) / 100.0
                    src = SourceRef(
                        label="Yahoo ^TNX",
                        url="https://finance.yahoo.com/quote/%5ETNX/",
                        detail=f"US 10-Year Treasury Yield ({float(yield_pct):.2f}%)",
                    )
                    _CACHE.set("macro:tnx", (rf, src), ttl_seconds=60 * 60 * 6)
                    return rf, src
            except Exception:
                continue

        return None, None

    def _fetch_nasdaq_street_ttm_eps(
        self, symbol: str
    ) -> tuple[float | None, date | None, SourceRef | None]:
        """Fetch trailing 4-quarter Street actual EPS from Nasdaq earnings-surprise endpoint."""
        for cand in nasdaq_symbol_candidates(symbol):
            url = NASDAQ_SURPRISE_URL.format(symbol=urllib.parse.quote(cand))
            payload = self._fetch_nasdaq_json(url)
            if not payload:
                continue
            rows = (((payload.get("data") or {}).get("earningsSurpriseTable") or {}).get("rows")) or []
            if len(rows) < 4:
                continue
            q4 = rows[:4]
            eps_vals = [r.get("eps") for r in q4]
            if not all(isinstance(v, (int, float)) for v in eps_vals):
                continue
            latest_q_label = str(q4[0].get("fiscalQtrEnd") or "").strip()
            latest_q_dt = _parse_fiscal_month_year(latest_q_label)
            ttm_sum = sum(float(v) for v in eps_vals)
            q_breakdown = ", ".join(f"{r.get('fiscalQtrEnd')}: ${float(r['eps']):.2f}" for r in q4)
            page_url = NASDAQ_EARNINGS_PAGE_URL.format(symbol_lower=urllib.parse.quote(cand.lower()))
            src = SourceRef(
                label="Nasdaq Street Actuals",
                url=page_url,
                detail=f"4Q sum ({q_breakdown})",
            )
            return ttm_sum, latest_q_dt, src
        return None, None, None

    def get_valuation_inputs(self, symbol: str, history_years: int = 3) -> ValuationInputs:
        sym = symbol.strip().upper()
        cache_key = f"val_inputs:{sym}:{history_years}"
        cached = _CACHE.get(cache_key)
        if cached is not None:
            return cached

        company = self._lookup_sec_company(sym)
        if not company:
            raise SymbolNotFoundError(
                f"Ticker '{sym}' was not found in SEC EDGAR filings. "
                "Penman Chapter 3 valuation supports US SEC-reporting equities."
            )

        cik = company["cik"]
        ticker = company["ticker"]
        yahoo_sym = urllib.parse.quote(ticker.replace(".", "-"))
        yahoo_quote_url = YAHOO_QUOTE_PAGE_URL.format(symbol=yahoo_sym)
        yahoo_div_url = YAHOO_DIVIDENDS_PAGE_URL.format(symbol=yahoo_sym)
        nasdaq_earnings_url = NASDAQ_EARNINGS_PAGE_URL.format(symbol_lower=urllib.parse.quote(ticker.lower()))

        facts_url = SEC_FACTS_URL.format(cik=cik)
        facts_raw = self._http_get(facts_url, self.sec_user_agent)
        company_facts = json.loads(facts_raw.decode("utf-8"))

        current_price, price_dt, weekly_prices, dividends, splits, currency = (
            self._fetch_yahoo_quote_dividends_splits(ticker)
        )
        bvps_records = build_bvps_records(company_facts, splits, cik=cik)
        if not bvps_records:
            raise ProviderError(
                f"No usable balance-sheet book value filings found in SEC EDGAR for {ticker}."
            )

        bvps_by_date = {rec["date"]: rec for rec in bvps_records}
        bvps_dates = [rec["date"] for rec in bvps_records]
        latest_q_rec = bvps_records[-1]
        latest_q_dt = latest_q_rec["date"]
        latest_q_bps = latest_q_rec["bvps"]
        latest_q_bps_source = latest_q_rec["source"]

        annual_eps_records = extract_annual_eps_records(company_facts, splits, cik=cik)
        if not annual_eps_records:
            raise ProviderError(
                f"No annual EPS filings found in SEC EDGAR 10-K/20-F for {ticker}."
            )

        def find_nearest_bps_record(target: date) -> dict[str, Any] | None:
            if target in bvps_by_date:
                return bvps_by_date[target]
            idx = bisect.bisect_left(bvps_dates, target)
            best: tuple[int, dict[str, Any]] | None = None
            for cand in (idx - 1, idx, idx + 1):
                if 0 <= cand < len(bvps_dates):
                    gap = abs((bvps_dates[cand] - target).days)
                    if gap <= 10 and (best is None or gap < best[0]):
                        best = (gap, bvps_by_date[bvps_dates[cand]])
            return best[1] if best else None

        sorted_fy_ends = sorted(annual_eps_records.keys())
        selected_ends = sorted_fy_ends[-history_years:]

        historical: list[HistoricalYear] = []
        for i, fy_end in enumerate(selected_ends):
            prev_fy_end = (
                selected_ends[i - 1]
                if i > 0
                else (
                    sorted_fy_ends[-history_years - 1]
                    if len(sorted_fy_ends) > history_years
                    else fy_end - timedelta(days=365)
                )
            )
            fy_divs = [(div_dt, amt) for div_dt, amt in dividends if prev_fy_end < div_dt <= fy_end]
            annual_div = sum(amt for _, amt in fy_divs)
            if fy_divs:
                payout_summary = ", ".join(f"${amt:.2f}" for _, amt in fy_divs)
                dps_detail = f"{len(fy_divs)} payout(s) in FY ({payout_summary})"
            else:
                dps_detail = "No cash dividends recorded in fiscal year"
            dps_source = SourceRef(label="Yahoo Dividends", url=yahoo_div_url, detail=dps_detail)

            bps_rec = find_nearest_bps_record(fy_end)
            eps_val, eps_src = annual_eps_records[fy_end]

            historical.append(
                HistoricalYear(
                    fiscal_year=f"FY{fy_end.year}",
                    period_end=fy_end.isoformat(),
                    bps=bps_rec["bvps"] if bps_rec else None,
                    eps=eps_val,
                    dps=annual_div,
                    equity=bps_rec["equity"] if bps_rec else None,
                    shares=bps_rec["shares"] if bps_rec else None,
                    bps_source=bps_rec["source"] if bps_rec else None,
                    eps_source=eps_src,
                    dps_source=dps_source,
                )
            )

        # Anchor B0 at the most recent fiscal year-end so clean surplus B1 = B0 + EPS1 - DPS1 holds
        anchor_fy = historical[-1]
        anchor_fy_end = date.fromisoformat(anchor_fy.period_end)
        anchor_bps = anchor_fy.bps if anchor_fy.bps is not None else latest_q_bps
        anchor_period_end = anchor_fy.period_end if anchor_fy.bps is not None else latest_q_dt.isoformat()
        anchor_bps_source = anchor_fy.bps_source if anchor_fy.bps is not None else latest_q_bps_source

        # Fetch forward consensus EPS from Nasdaq public analyst endpoint (normalizing MOG-A -> MOG.A)
        yearly_est, quarterly_est, nasdaq_sym = self._fetch_nasdaq_forecasts(ticker)
        nasdaq_earnings_url = NASDAQ_EARNINGS_PAGE_URL.format(
            symbol_lower=urllib.parse.quote(nasdaq_sym.lower())
        )
        hist_dps_vals = [h.dps or 0.0 for h in historical]
        dps1, dps2 = estimate_forward_dps(dividends, hist_dps_vals)

        if dps1 == 0.0:
            dps1_detail = "No dividend paid in trailing 12 months"
            dps2_detail = "No dividend paid in trailing 12 months"
        else:
            dps1_detail = "Annualized indicated dividend from latest Yahoo dividend payouts"
            if dps2 > dps1 and dps1 > 0:
                pct_g = ((dps2 - dps1) / dps1) * 100.0
                dps2_detail = f"Projected from trailing annual DPS growth (+{pct_g:.1f}%, capped at 10%)"
            else:
                dps2_detail = "Carried forward from indicated Year 1 DPS"

        dps1_source = SourceRef(label="Yahoo Dividends", url=yahoo_div_url, detail=dps1_detail)
        dps2_source = SourceRef(label="Yahoo Dividends", url=yahoo_div_url, detail=dps2_detail)

        # Align FY+1 and FY+2 strictly after anchor_fy_end (clean surplus alignment)
        future_est = [
            row for row in yearly_est if (row["end_date"] - anchor_fy_end).days > 45
        ]
        forecasts: list[ForecastYear] = []
        for idx, row in enumerate(future_est[:2]):
            detail_parts = []
            if row["num_estimates"]:
                detail_parts.append(f"{row['num_estimates']} analyst estimates")
            if row["eps_low"] is not None and row["eps_high"] is not None:
                detail_parts.append(f"range ${row['eps_low']:.2f}–${row['eps_high']:.2f}")
            eps_src = SourceRef(
                label="Nasdaq Consensus",
                url=nasdaq_earnings_url,
                detail=", ".join(detail_parts) or "Consensus EPS forecast",
            )
            forecasts.append(
                ForecastYear(
                    fiscal_year=f"FY{row['end_date'].year}E",
                    period_end=row["label"],
                    eps=row["eps"],
                    dps=dps1 if idx == 0 else dps2,
                    eps_low=row["eps_low"],
                    eps_high=row["eps_high"],
                    num_estimates=row["num_estimates"],
                    source="Nasdaq analyst consensus",
                    eps_source=eps_src,
                    dps_source=dps1_source if idx == 0 else dps2_source,
                )
            )

        # Fallback if analyst consensus is unavailable for 1 or both forward years
        last_eps = anchor_fy.eps if anchor_fy.eps is not None else 0.0
        fallback_eps_src = SourceRef(
            label="Trailing SEC 10-K",
            url=anchor_fy.eps_source.url if anchor_fy.eps_source else build_sec_filing_url(cik, None),
            detail="No analyst consensus available; carried forward from latest 10-K EPS",
        )
        while len(forecasts) < 2:
            step = len(forecasts) + 1
            est_year = anchor_fy_end.year + step
            fallback_eps = forecasts[-1].eps if forecasts else last_eps
            forecasts.append(
                ForecastYear(
                    fiscal_year=f"FY{est_year}E",
                    period_end=f"FY{est_year} (est.)",
                    eps=fallback_eps,
                    dps=dps1 if step == 1 else dps2,
                    source="Trailing EPS fallback (editable)",
                    eps_source=fallback_eps_src,
                    dps_source=dps1_source if step == 1 else dps2_source,
                )
            )

        price_source = SourceRef(
            label="Yahoo Finance",
            url=yahoo_quote_url,
            detail=f"Market close / latest quote on {price_dt.isoformat()}",
        )

        # Automated GAAP vs. Street (Non-GAAP) consensus check + trailing after-tax SBC/share
        street_ttm_eps, street_end_dt, street_src = self._fetch_nasdaq_street_ttm_eps(nasdaq_sym)
        if street_end_dt is not None:
            gaap_comp_eps, gaap_period_label = extract_ttm_gaap_eps(
                company_facts, splits, street_end_dt, annual_eps_records
            )
        else:
            gaap_comp_eps = anchor_fy.eps
            gaap_period_label = f"{anchor_fy.fiscal_year} 10-K"

        sbc_per_share, sbc_src = extract_latest_sbc_per_share(company_facts, splits, cik=cik)
        rf_rate, rf_src = self._fetch_risk_free_rate()
        gaap_check = build_gaap_check(
            street_ttm_eps=street_ttm_eps,
            gaap_comparable_eps=gaap_comp_eps,
            gaap_period_label=gaap_period_label,
            sbc_per_share=sbc_per_share,
            sbc_source=sbc_src,
            street_source=street_src,
        )

        notes = (
            "Historical BPS & EPS from SEC EDGAR 10-K filings (split-adjusted); "
            "price & DPS from Yahoo Finance; forward EPS from Nasdaq analyst consensus. "
            "Forward EPS, DPS, and required return r can be edited live to challenge market expectations."
        )
        if latest_q_dt > anchor_fy_end:
            notes += (
                f" Note: Anchor B0 uses {anchor_fy.fiscal_year} year-end (${anchor_bps:.2f}) "
                f"to align clean-surplus accounting with {forecasts[0].fiscal_year}; "
                f"latest quarterly BPS as of {latest_q_dt.isoformat()} is ${latest_q_bps:.2f}."
            )

        # Build up to 10-year historical Penman timeline (annual fiscal year-ends + Today)
        price_dates = [d for d, _ in weekly_prices]

        def find_nearest_price(target: date) -> float | None:
            if not price_dates:
                return None
            idx = bisect.bisect_left(price_dates, target)
            best: tuple[int, float] | None = None
            for cand in (idx - 1, idx, idx + 1):
                if 0 <= cand < len(price_dates):
                    gap = abs((price_dates[cand] - target).days)
                    if gap <= 21 and (best is None or gap < best[0]):
                        best = (gap, weekly_prices[cand][1])
            return best[1] if best else None

        timeline_fy_ends = sorted_fy_ends[-10:]
        annual_rows: list[dict[str, Any]] = []
        for idx_fy, fy_end in enumerate(timeline_fy_ends):
            prev_end = (
                timeline_fy_ends[idx_fy - 1]
                if idx_fy > 0
                else (
                    sorted_fy_ends[-len(timeline_fy_ends) - 1]
                    if len(sorted_fy_ends) > len(timeline_fy_ends)
                    else fy_end - timedelta(days=365)
                )
            )
            bps_rec = find_nearest_bps_record(fy_end)
            eps_val, _ = annual_eps_records[fy_end]
            fy_div_sum = sum(amt for div_dt, amt in dividends if prev_end < div_dt <= fy_end)
            annual_rows.append(
                {
                    "fy_end": fy_end,
                    "label": f"FY{fy_end.year}",
                    "bps": bps_rec["bvps"] if bps_rec else None,
                    "eps": eps_val,
                    "dps": fy_div_sum,
                    "price": find_nearest_price(fy_end),
                }
            )

        historical_timeline: list[HistoricalTimelinePoint] = []
        f1, f2 = forecasts[0], forecasts[1]
        for idx_fy, row in enumerate(annual_rows):
            is_last_fy = idx_fy == len(annual_rows) - 1
            # Avoid duplicating the anchor FY when Today is within 120 days of FY-end
            if is_last_fy and (price_dt - row["fy_end"]).days <= 120:
                continue
            if row["price"] is None or row["bps"] is None or row["price"] <= 0:
                continue

            if idx_fy + 2 < len(annual_rows):
                y1_row = annual_rows[idx_fy + 1]
                y2_row = annual_rows[idx_fy + 2]
                e1, d1 = y1_row["eps"], y1_row["dps"]
                e2, d2 = y2_row["eps"], y2_row["dps"]
                basis_tag = "realized"
            elif idx_fy + 1 < len(annual_rows):
                y1_row = annual_rows[idx_fy + 1]
                e1, d1 = y1_row["eps"], y1_row["dps"]
                e2, d2 = f1.eps, f1.dps
                basis_tag = "mixed"
            else:
                e1, d1 = f1.eps, f1.dps
                e2, d2 = f2.eps, f2.dps
                basis_tag = "forecast"

            historical_timeline.append(
                HistoricalTimelinePoint(
                    label=row["label"],
                    date=row["fy_end"].isoformat(),
                    price=row["price"],
                    b0=row["bps"],
                    eps1=e1,
                    dps1=d1,
                    eps2=e2,
                    dps2=d2,
                    is_current=False,
                    basis=basis_tag,
                )
            )

        # Always append Today's live point using current price, anchor B0, and live forward forecasts
        historical_timeline.append(
            HistoricalTimelinePoint(
                label="Today",
                date=price_dt.isoformat(),
                price=current_price,
                b0=anchor_bps,
                eps1=f1.eps,
                dps1=f1.dps,
                eps2=f2.eps,
                dps2=f2.dps,
                is_current=True,
                basis="forecast",
            )
        )

        inputs = ValuationInputs(
            symbol=ticker,
            name=company["name"],
            currency=currency,
            provider=self.name,
            current_price=current_price,
            price_date=price_dt.isoformat(),
            anchor_bps=anchor_bps,
            anchor_period_end=anchor_period_end,
            historical=historical,
            forecasts=forecasts,
            quarterly_estimates=quarterly_est[:4],
            historical_timeline=historical_timeline,
            latest_quarterly_bps=latest_q_bps,
            latest_quarterly_bps_date=latest_q_dt.isoformat(),
            price_source=price_source,
            anchor_bps_source=anchor_bps_source,
            latest_quarterly_bps_source=latest_q_bps_source,
            risk_free_rate=rf_rate,
            risk_free_source=rf_src,
            gaap_check=gaap_check,
            notes=notes,
        )
        _CACHE.set(cache_key, inputs, ttl_seconds=60 * 30)
        return inputs

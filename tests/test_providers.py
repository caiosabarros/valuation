"""Unit tests for P/B data providers, split adjustments, parsing, and API handlers."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from unittest.mock import patch

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
API_DIR = os.path.join(ROOT_DIR, "api")
if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from _providers import PBDataPoint, PBSeries, ProviderError, get_provider  # noqa: E402
from _providers.base import ForecastYear, HistoricalTimelinePoint, HistoricalYear, ValuationInputs  # noqa: E402
from _providers.penman import build_penman_report, calculate_penman_ch3  # noqa: E402
from _providers.sec_yahoo import (  # noqa: E402
    build_bvps_records,
    build_bvps_timeline,
    build_gaap_check,
    build_sec_filing_url,
    compute_pb_series,
    estimate_forward_dps,
    extract_annual_eps,
    extract_annual_eps_records,
    extract_latest_sbc_per_share,
    extract_ttm_gaap_eps,
    interpolate_bvps,
    nasdaq_symbol_candidates,
    parse_ishares_pb_html,
    parse_multpl_pb_html,
)
from pb import handle_pb_request  # noqa: E402
from search import handle_search_request  # noqa: E402
from valuation import handle_valuation_request  # noqa: E402


SAMPLE_MULTPL_HTML = """
<html><body>
<table id="datatable">
  <tr><th>Date</th><th>Value</th></tr>
  <tr><td>Dec 31, 2025</td><td> 4.92 † </td></tr>
  <tr><td>Sep 30, 2025</td><td>4.71</td></tr>
  <tr><td>Jun 30, 2020</td><td>3.45</td></tr>
  <tr><td>Dec 31, 2010</td><td>2.15</td></tr>
</table>
</body></html>
"""


class TestMultplAndIsharesParsing(unittest.TestCase):
    def test_parses_and_filters_by_years(self) -> None:
        points = parse_multpl_pb_html(SAMPLE_MULTPL_HTML, years=10, today=date(2026, 1, 15))
        self.assertEqual([p.date for p in points], ["2020-06-30", "2025-09-30", "2025-12-31"])
        self.assertAlmostEqual(points[-1].value, 4.92)

    def test_parses_ishares_ivv_pb_and_date(self) -> None:
        sample_html = (
            '&quot;priceBook&quot;:{&quot;asOfDate&quot;:20261204,&quot;formattedValue&quot;:&quot;5.36&quot;}'
            '<span webqc-datapoint="fundamentalsAndRisk-priceBook">5.36</span>'
        )
        as_of, pb = parse_ishares_pb_html(sample_html)
        self.assertEqual(as_of, date(2026, 12, 4))
        self.assertAlmostEqual(pb, 5.36)

    def test_interpolate_bvps_midpoint(self) -> None:
        anchors = [(date(2024, 1, 1), 1000.0), (date(2025, 1, 1), 1200.0)]
        mid = interpolate_bvps(date(2024, 7, 2), anchors)
        self.assertTrue(1095.0 < mid < 1105.0)


class TestSplitAdjustedBVPS(unittest.TestCase):
    def test_split_adjustment_and_pb_calculation(self) -> None:
        # Simulate a 4-for-1 split on 2020-08-31.
        # Pre-split filing (filed 2019-11-01): Equity = $100B, Shares = 4B -> post-split shares = 16B -> BVPS = $6.25.
        # Post-split filing (filed 2021-11-01): Equity = $120B, Shares = 16B -> BVPS = $7.50.
        company_facts = {
            "facts": {
                "us-gaap": {
                    "StockholdersEquity": {
                        "units": {
                            "USD": [
                                {"end": "2019-09-30", "filed": "2019-11-01", "form": "10-K", "val": 100_000_000_000},
                                {"end": "2021-09-30", "filed": "2021-11-01", "form": "10-K", "val": 120_000_000_000},
                            ]
                        }
                    },
                    "CommonStockSharesOutstanding": {
                        "units": {
                            "shares": [
                                {"end": "2019-09-30", "filed": "2019-11-01", "form": "10-K", "val": 4_000_000_000},
                                {"end": "2021-09-30", "filed": "2021-11-01", "form": "10-K", "val": 16_000_000_000},
                            ]
                        }
                    },
                }
            }
        }
        splits = [(date(2020, 8, 31), 4.0)]
        bvps = build_bvps_timeline(company_facts, splits)
        self.assertEqual(len(bvps), 2)
        self.assertEqual(bvps[0][0], date(2019, 9, 30))
        self.assertAlmostEqual(bvps[0][1], 6.25)
        self.assertEqual(bvps[1][0], date(2021, 9, 30))
        self.assertAlmostEqual(bvps[1][1], 7.50)

        # Yahoo split-adjusted prices: $62.50 in Jan 2020 (P/B = 10x), $150.00 in Jan 2022 (P/B = 20x)
        prices = [
            (date(2020, 1, 15), 62.50),
            (date(2022, 1, 15), 150.00),
        ]
        points, neg_count = compute_pb_series(prices, bvps, years=10, today=date(2026, 1, 15))
        self.assertEqual(neg_count, 0)
        self.assertEqual(len(points), 2)
        self.assertAlmostEqual(points[0].value, 10.0)
        self.assertAlmostEqual(points[1].value, 20.0)

    def test_multiclass_fallback_to_weighted_avg_shares(self) -> None:
        # Multi-class filer: CommonStockSharesOutstanding reports only Class A (2B),
        # while total weighted average shares across all classes is 10B.
        company_facts = {
            "facts": {
                "us-gaap": {
                    "StockholdersEquity": {
                        "units": {
                            "USD": [
                                {"end": "2024-12-31", "filed": "2025-02-01", "form": "10-K", "val": 200_000_000_000},
                            ]
                        }
                    },
                    "CommonStockSharesOutstanding": {
                        "units": {
                            "shares": [
                                {"end": "2024-12-31", "filed": "2025-02-01", "form": "10-K", "val": 2_000_000_000},
                            ]
                        }
                    },
                    "WeightedAverageNumberOfSharesOutstandingBasic": {
                        "units": {
                            "shares": [
                                {
                                    "start": "2024-10-01",
                                    "end": "2024-12-31",
                                    "filed": "2025-02-01",
                                    "form": "10-K",
                                    "val": 10_000_000_000,
                                },
                            ]
                        }
                    },
                }
            }
        }
        bvps = build_bvps_timeline(company_facts, splits=[])
        self.assertEqual(len(bvps), 1)
        self.assertAlmostEqual(bvps[0][1], 20.0)

    def test_negative_book_value_is_omitted_and_counted(self) -> None:
        prices = [(date(2025, 1, 15), 100.0)]
        bvps = [(date(2024, 12, 31), -5.0)]
        points, neg_count = compute_pb_series(prices, bvps, years=10, today=date(2026, 1, 15))
        self.assertEqual(points, [])
        self.assertEqual(neg_count, 1)


class TestProviderRegistryAndHandlers(unittest.TestCase):
    def test_unknown_provider_raises(self) -> None:
        with self.assertRaises(ProviderError):
            get_provider("does_not_exist")

    def test_pb_handler_rejects_bad_years(self) -> None:
        status, payload, _ = handle_pb_request({"symbol": ["SP500"], "years": ["abc"]})
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_pb_handler_defaults_to_sp500(self) -> None:
        fake_series = PBSeries(
            symbol="SP500",
            name="S&P 500 Index",
            provider="mock",
            frequency="quarterly",
            points=[
                PBDataPoint(date="2024-12-31", value=4.5),
                PBDataPoint(date="2025-12-31", value=5.0),
            ],
        )

        class FakeProvider:
            name = "mock"

            def get_pb(self, symbol: str, years: int = 10) -> PBSeries:
                self.called_with = (symbol, years)
                return fake_series

        fake = FakeProvider()
        with patch("pb.get_provider", return_value=fake):
            status, payload, cache = handle_pb_request({})
        self.assertEqual(status, 200)
        self.assertEqual(fake.called_with, ("SP500", 10))
        self.assertEqual(payload["stats"]["latest"], 5.0)
        self.assertEqual(payload["stats"]["average"], 4.75)
        self.assertIn("s-maxage", cache)

    def test_search_handler_returns_normalized_payload(self) -> None:
        from _providers.base import SearchResult

        class FakeProvider:
            name = "mock"

            def search(self, query: str, limit: int = 8) -> list[SearchResult]:
                return [SearchResult(symbol="AAPL", name="Apple Inc.", exchange="US")]

        with patch("search.get_provider", return_value=FakeProvider()):
            status, payload, _ = handle_search_request({"q": ["aapl"]})
        self.assertEqual(status, 200)
        self.assertEqual(payload["provider"], "mock")
        self.assertEqual(payload["results"][0]["symbol"], "AAPL")


class TestPenmanChapter3Valuation(unittest.TestCase):
    def test_exact_penman_math_and_reverse_engineered_g(self) -> None:
        # B0 = 10, r = 10%, EPS1 = 3, DPS1 = 1 -> B1 = 12, RE1 = 3 - 1 = 2
        # EPS2 = 4.2, DPS2 = 1.2 -> B2 = 15, RE2 = 4.2 - 1.2 = 3
        # No-growth V0 = 10 + 2/1.1 + 3/(0.10*1.1) = 10 + 1.81818 + 27.27273 = 39.09091
        # At true g = 4% (0.04): P0 = 10 + 2/1.1 + 3/(0.06*1.1) = 57.27273
        res = calculate_penman_ch3(
            current_price=57.272727,
            b0=10.0,
            eps1=3.0,
            dps1=1.0,
            eps2=4.2,
            dps2=1.2,
            required_return=0.10,
        )
        self.assertAlmostEqual(res["noGrowthValue"], 39.09, places=2)
        self.assertAlmostEqual(res["speculativeGrowthValue"], 18.18, places=2)
        self.assertAlmostEqual(res["impliedGrowthRate"], 0.04, places=4)
        self.assertEqual(res["projectedYears"][0]["closingBps"], 12.0)
        self.assertEqual(res["projectedYears"][1]["closingBps"], 15.0)
        self.assertEqual(res["projectedYears"][0]["residualEarnings"], 2.0)
        self.assertEqual(res["projectedYears"][1]["residualEarnings"], 3.0)

    def test_non_positive_re2_returns_none_g_with_explanation(self) -> None:
        res = calculate_penman_ch3(
            current_price=25.0,
            b0=20.0,
            eps1=1.5,
            dps1=0.5,
            eps2=1.5,
            dps2=0.5,
            required_return=0.10,
        )
        self.assertIsNone(res["impliedGrowthRate"])
        self.assertIsNotNone(res["impliedGrowthNote"])

    def test_annual_eps_split_adjustment(self) -> None:
        # 4:1 split on 2020-08-31 divides pre-split $12 EPS to $3 post-split
        facts = {
            "facts": {
                "us-gaap": {
                    "EarningsPerShareDiluted": {
                        "units": {
                            "USD/shares": [
                                {
                                    "start": "2018-10-01",
                                    "end": "2019-09-28",
                                    "filed": "2019-11-01",
                                    "form": "10-K",
                                    "val": 12.0,
                                },
                                {
                                    "start": "2020-10-01",
                                    "end": "2021-09-25",
                                    "filed": "2021-11-01",
                                    "form": "10-K",
                                    "val": 5.61,
                                },
                            ]
                        }
                    }
                }
            }
        }
        eps = extract_annual_eps(facts, splits=[(date(2020, 8, 31), 4.0)])
        self.assertAlmostEqual(eps[date(2019, 9, 28)], 3.0)
        self.assertAlmostEqual(eps[date(2021, 9, 25)], 5.61)

    def test_forward_dps_estimation(self) -> None:
        divs = [
            (date(2026, 2, 10), 0.26),
            (date(2026, 5, 10), 0.27),
            (date(2026, 8, 10), 0.27),
            (date(2026, 11, 10), 0.27),
        ]
        dps1, dps2 = estimate_forward_dps(divs, [0.96, 1.00, 1.04], today=date(2026, 12, 7))
        self.assertAlmostEqual(dps1, 1.08)
        self.assertGreaterEqual(dps2, dps1)

        # Non-dividend payer
        self.assertEqual(estimate_forward_dps([], [0.0, 0.0], today=date(2026, 12, 7)), (0.0, 0.0))

    def test_valuation_handler_validation_and_report(self) -> None:
        status, payload, _ = handle_valuation_request({})
        self.assertEqual(status, 400)

        status, payload, _ = handle_valuation_request({"symbol": ["SP500"]})
        self.assertEqual(status, 400)

        sample_inputs = ValuationInputs(
            symbol="TEST",
            name="Test Corp",
            currency="USD",
            provider="mock",
            current_price=57.27,
            price_date="2026-12-07",
            anchor_bps=10.0,
            anchor_period_end="2025-12-31",
            historical=[
                HistoricalYear("FY2024", "2024-12-31", bps=9.0, eps=2.4, dps=0.8),
                HistoricalYear("FY2025", "2025-12-31", bps=10.0, eps=2.7, dps=0.9),
            ],
            forecasts=[
                ForecastYear("FY2026E", "Dec 2026", eps=3.0, dps=1.0),
                ForecastYear("FY2027E", "Dec 2027", eps=4.2, dps=1.2),
            ],
            historical_timeline=[
                HistoricalTimelinePoint("FY2024", "2024-12-31", 40.0, 9.0, 2.7, 0.9, 3.0, 1.0, False, "mixed"),
                HistoricalTimelinePoint("Today", "2026-12-07", 57.27, 10.0, 3.0, 1.0, 4.2, 1.2, True, "forecast"),
            ],
        )

        class FakeProvider:
            def get_valuation_inputs(self, symbol: str, history_years: int = 3) -> ValuationInputs:
                return sample_inputs

        with patch("valuation.get_provider", return_value=FakeProvider()):
            status, payload, cache = handle_valuation_request({"symbol": ["TEST"], "r": ["10"]})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(payload["valuation"]["impliedGrowthRate"], 0.04, places=3)
        self.assertGreaterEqual(len(payload["sensitivity"]), 5)
        self.assertEqual(len(payload["historicalDecomposition"]), 2)
        self.assertEqual(payload["historicalDecomposition"][-1]["label"], "Today")
        self.assertAlmostEqual(payload["historicalDecomposition"][-1]["noGrowthValue"], 39.09, places=2)
        self.assertIn("s-maxage", cache)

    def test_sec_filing_url_and_source_refs(self) -> None:
        url = build_sec_filing_url("0000320193", "0000320193-26-000026")
        self.assertEqual(
            url,
            "https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/0000320193-26-000026-index.htm",
        )
        facts = {
            "facts": {
                "us-gaap": {
                    "StockholdersEquity": {
                        "units": {
                            "USD": [
                                {
                                    "end": "2026-09-26",
                                    "filed": "2026-11-03",
                                    "form": "10-K",
                                    "accn": "0000320193-26-000026",
                                    "val": 112_093_000_000,
                                }
                            ]
                        }
                    },
                    "CommonStockSharesOutstanding": {
                        "units": {
                            "shares": [
                                {
                                    "end": "2026-09-26",
                                    "filed": "2026-11-03",
                                    "form": "10-K",
                                    "accn": "0000320193-26-000026",
                                    "val": 14_540_000_000,
                                }
                            ]
                        }
                    },
                    "EarningsPerShareDiluted": {
                        "units": {
                            "USD/shares": [
                                {
                                    "start": "2025-09-28",
                                    "end": "2026-09-26",
                                    "filed": "2026-11-03",
                                    "form": "10-K",
                                    "accn": "0000320193-26-000026",
                                    "val": 8.98,
                                }
                            ]
                        }
                    },
                }
            }
        }
        bps_recs = build_bvps_records(facts, splits=[], cik="0000320193")
        self.assertEqual(len(bps_recs), 1)
        self.assertEqual(bps_recs[0]["source"].url, url)
        self.assertIn("Equity $112.09B", bps_recs[0]["source"].detail)

        eps_recs = extract_annual_eps_records(facts, splits=[], cik="0000320193")
        eps_val, eps_src = eps_recs[date(2026, 9, 26)]
        self.assertAlmostEqual(eps_val, 8.98)
        self.assertEqual(eps_src.url, url)
        self.assertIn("EarningsPerShareDiluted", eps_src.detail)

    def test_nasdaq_symbol_candidates_and_gaap_check(self) -> None:
        self.assertEqual(nasdaq_symbol_candidates("MOG-A"), ["MOG.A", "MOG-A"])
        self.assertEqual(nasdaq_symbol_candidates("BRK.B"), ["BRK.B", "BRK-B"])
        self.assertEqual(nasdaq_symbol_candidates("AAPL"), ["AAPL"])

        inflated = build_gaap_check(
            street_ttm_eps=4.07,
            gaap_comparable_eps=3.33,
            gaap_period_label="FY2026 10-K",
            sbc_per_share=0.65,
            sbc_source=None,
            street_source=None,
        )
        self.assertEqual(inflated.status, "non_gaap_inflated")
        self.assertAlmostEqual(inflated.spread_per_share, -0.74, places=2)
        self.assertAlmostEqual(inflated.gaap_to_street_ratio, 3.33 / 4.07, places=4)

        aligned = build_gaap_check(
            street_ttm_eps=8.81,
            gaap_comparable_eps=8.98,
            gaap_period_label="FY2026 10-K",
            sbc_per_share=0.60,
            sbc_source=None,
            street_source=None,
        )
        self.assertEqual(aligned.status, "gaap_aligned")

        gain = build_gaap_check(
            street_ttm_eps=12.36,
            gaap_comparable_eps=13.11,
            gaap_period_label="FY2026 10-K",
            sbc_per_share=0.40,
            sbc_source=None,
            street_source=None,
        )
        self.assertEqual(gain.status, "gaap_above_street")

    def test_extract_sbc_per_share_and_ttm_gaap_eps(self) -> None:
        facts = {
            "facts": {
                "us-gaap": {
                    "ShareBasedCompensation": {
                        "units": {
                            "USD": [
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-12-31",
                                    "filed": "2026-02-15",
                                    "form": "10-K",
                                    "accn": "0000019617-26-000001",
                                    "val": 1_000_000_000,
                                }
                            ]
                        }
                    },
                    "IncomeTaxExpenseBenefit": {
                        "units": {
                            "USD": [
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-12-31",
                                    "filed": "2026-02-15",
                                    "form": "10-K",
                                    "val": 2_000_000_000,
                                }
                            ]
                        }
                    },
                    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {
                        "units": {
                            "USD": [
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-12-31",
                                    "filed": "2026-02-15",
                                    "form": "10-K",
                                    "val": 10_000_000_000,
                                }
                            ]
                        }
                    },
                    "WeightedAverageNumberOfDilutedSharesOutstanding": {
                        "units": {
                            "shares": [
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-12-31",
                                    "filed": "2026-02-15",
                                    "form": "10-K",
                                    "val": 1_000_000_000,
                                }
                            ]
                        }
                    },
                    "EarningsPerShareDiluted": {
                        "units": {
                            "USD/shares": [
                                {
                                    "start": "2025-01-01",
                                    "end": "2025-09-30",
                                    "filed": "2025-11-01",
                                    "form": "10-Q",
                                    "val": 15.0,
                                },
                                {
                                    "start": "2026-01-01",
                                    "end": "2026-09-30",
                                    "filed": "2026-11-01",
                                    "form": "10-Q",
                                    "val": 18.0,
                                },
                            ]
                        }
                    },
                }
            }
        }
        sbc_sh, sbc_src = extract_latest_sbc_per_share(facts, splits=[], cik="0000019617")
        # $1B / 1B shares = $1.00 pre-tax; 20% tax rate -> $0.80 after tax
        self.assertAlmostEqual(sbc_sh, 0.80)
        self.assertIsNotNone(sbc_src)

        from _providers.base import SourceRef
        annual = {date(2025, 12, 31): (20.0, SourceRef("SEC 10-K", "https://sec.gov"))}
        # TTM = 20.0 (FY25) + 18.0 (9M26) - 15.0 (9M25) = 23.0
        ttm_val, label = extract_ttm_gaap_eps(facts, splits=[], target_end=date(2026, 9, 30), annual_eps_records=annual)
        self.assertAlmostEqual(ttm_val, 23.0)
        self.assertIn("TTM", label)


if __name__ == "__main__":
    unittest.main()

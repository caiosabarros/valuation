"""Vercel Python serverless endpoint: GET /api/valuation?symbol=AAPL&r=0.10."""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs, urlparse

# Ensure sibling _providers package is importable both on Vercel and locally
_API_DIR = os.path.dirname(os.path.abspath(__file__))
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from _providers import ProviderError, build_penman_report, get_provider  # noqa: E402


def handle_valuation_request(params: dict[str, list[str]]) -> tuple[int, dict[str, Any], str]:
    """Process a Penman Chapter 3 valuation query and return (status, payload, cache_control)."""
    symbol = (params.get("symbol", [""])[0] or "").strip().upper()
    if not symbol:
        return (400, {"error": "Missing required 'symbol' query parameter (e.g., symbol=AAPL)."}, "no-store")

    if symbol in {"SP500", "^GSPC", "S&P500", "S&P 500", "SPX"}:
        return (
            400,
            {
                "error": (
                    "Penman Chapter 3 valuation requires an individual equity ticker "
                    "(e.g., AAPL, MSFT, JPM, NKE, CSCO) rather than an index."
                )
            },
            "no-store",
        )

    r_raw = (params.get("r", ["0.10"])[0] or "0.10").strip()
    provider_override = (params.get("provider", [""])[0] or "").strip() or None

    try:
        required_return = float(r_raw)
        if required_return > 1.0:
            # Allow passing percentage like "10" in addition to "0.10"
            required_return /= 100.0
        if not (0.01 <= required_return <= 0.50):
            raise ValueError("out of bounds")
    except ValueError:
        return (
            400,
            {"error": "Invalid required return 'r'; expected a value between 0.01 (1%) and 0.50 (50%)."},
            "no-store",
        )

    try:
        provider = get_provider(provider_override)
        inputs = provider.get_valuation_inputs(symbol=symbol, history_years=3)
        report = build_penman_report(inputs, required_return=required_return)
        return (
            200,
            report,
            "public, s-maxage=1800, stale-while-revalidate=43200",
        )
    except ProviderError as exc:
        return (exc.status_code, {"error": str(exc)}, "no-store")
    except ValueError as exc:
        return (422, {"error": str(exc)}, "no-store")
    except Exception as exc:  # pragma: no cover - defensive catch for serverless responses
        return (500, {"error": f"Unexpected server error: {exc}"}, "no-store")


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        status, payload, cache_control = handle_valuation_request(params)
        body = json.dumps(payload).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return

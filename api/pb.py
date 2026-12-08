"""Vercel Python serverless endpoint: GET /api/pb?symbol=SP500&years=10."""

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

from _providers import ProviderError, get_provider  # noqa: E402


def handle_pb_request(params: dict[str, list[str]]) -> tuple[int, dict[str, Any], str]:
    """Process a P/B query and return (status_code, json_payload, cache_control)."""
    symbol = (params.get("symbol", ["SP500"])[0] or "SP500").strip()
    years_raw = (params.get("years", ["10"])[0] or "10").strip()
    provider_override = (params.get("provider", [""])[0] or "").strip() or None

    try:
        years = max(1, min(30, int(years_raw)))
    except ValueError:
        return (
            400,
            {"error": "Invalid 'years' parameter; expected an integer between 1 and 30."},
            "no-store",
        )

    try:
        provider = get_provider(provider_override)
        series = provider.get_pb(symbol=symbol, years=years)
        return (
            200,
            series.to_dict(),
            "public, s-maxage=3600, stale-while-revalidate=86400",
        )
    except ProviderError as exc:
        return (exc.status_code, {"error": str(exc)}, "no-store")
    except Exception as exc:  # pragma: no cover - defensive catch for serverless responses
        return (500, {"error": f"Unexpected server error: {exc}"}, "no-store")


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        status, payload, cache_control = handle_pb_request(params)
        body = json.dumps(payload).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return

"""Vercel Python serverless endpoint: GET /api/search?q=apple."""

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


def handle_search_request(params: dict[str, list[str]]) -> tuple[int, dict[str, Any], str]:
    """Process an equity search query and return (status_code, json_payload, cache_control)."""
    query = (params.get("q", [""])[0] or "").strip()
    limit_raw = (params.get("limit", ["8"])[0] or "8").strip()
    provider_override = (params.get("provider", [""])[0] or "").strip() or None

    try:
        limit = max(1, min(20, int(limit_raw)))
    except ValueError:
        limit = 8

    try:
        provider = get_provider(provider_override)
        results = provider.search(query=query, limit=limit)
        return (
            200,
            {
                "query": query,
                "provider": provider.name,
                "results": [r.to_dict() for r in results],
            },
            "public, s-maxage=300, stale-while-revalidate=3600",
        )
    except ProviderError as exc:
        return (exc.status_code, {"error": str(exc)}, "no-store")
    except Exception as exc:  # pragma: no cover - defensive catch for serverless responses
        return (500, {"error": f"Unexpected server error: {exc}"}, "no-store")


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        status, payload, cache_control = handle_search_request(params)
        body = json.dumps(payload).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return

"""Local development server mirroring Vercel's routing (public/ + /api/*).

Usage:
    python dev_server.py
    PORT=3000 python dev_server.py
"""

from __future__ import annotations

import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(ROOT_DIR, "public")
API_DIR = os.path.join(ROOT_DIR, "api")

if API_DIR not in sys.path:
    sys.path.insert(0, API_DIR)

from pb import handle_pb_request  # noqa: E402
from search import handle_search_request  # noqa: E402
from valuation import handle_valuation_request  # noqa: E402


class LocalVercelHandler(SimpleHTTPRequestHandler):
    """Serves static files from public/ and routes /api/pb and /api/search."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=PUBLIC_DIR, **kwargs)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)

        if parsed.path == "/api/pb":
            status, payload, cache_control = handle_pb_request(parse_qs(parsed.query))
            self._send_json(status, payload, cache_control)
            return

        if parsed.path == "/api/search":
            status, payload, cache_control = handle_search_request(parse_qs(parsed.query))
            self._send_json(status, payload, cache_control)
            return

        if parsed.path == "/api/valuation":
            status, payload, cache_control = handle_valuation_request(parse_qs(parsed.query))
            self._send_json(status, payload, cache_control)
            return

        super().do_GET()

    def _send_json(self, status: int, payload: dict[str, Any], cache_control: str) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), LocalVercelHandler)
    print(f"Indicators dev server running at http://{host}:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

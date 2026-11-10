"""Serve the Steg Relay UI and its local text analysis endpoint."""

from __future__ import annotations

import argparse
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from common.errors import UnsupportedInput
from text_analysis import analyze_text

INDEX = Path(__file__).with_name("index.html")
MAX_TEXT_BYTES = 128 * 1024


class RelayHandler(BaseHTTPRequestHandler):
    def _respond(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, data):
        body = json.dumps(data, ensure_ascii=True, allow_nan=False).encode("utf-8")
        self._respond(status, "application/json; charset=utf-8", body)

    def do_GET(self):
        if self.path not in ("/", "/index.html"):
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        self._respond(HTTPStatus.OK, "text/html; charset=utf-8", INDEX.read_bytes())

    def do_POST(self):
        if self.path != "/api/analyze-text":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
            return
        if self.headers.get_content_type() != "application/octet-stream":
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Send the original UTF-8 text bytes."})
            return

        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if size < 0:
            self._json(HTTPStatus.LENGTH_REQUIRED, {"error": "A valid Content-Length is required."})
            return
        if size > MAX_TEXT_BYTES:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Use up to 128 KiB of text."})
            return

        raw_text = self.rfile.read(size)
        if len(raw_text) != size:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "The upload was incomplete."})
            return

        try:
            result = analyze_text(raw_text)
        except UnsupportedInput as error:
            self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)})
            return

        paths = {
            name: {key: path[key] for key in ("decision", "score", "threshold", "evidence", "warnings")}
            for name, path in result.details.get("paths", {}).items()
        }
        self._json(HTTPStatus.OK, {"decision": result.decision, "warnings": result.warnings, "paths": paths})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), RelayHandler) as server:
        print(f"Steg Relay is available at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

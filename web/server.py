"""Serve Steg Relay's local image and text tools."""

from __future__ import annotations

import argparse
import base64
import binascii
import io
import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
from PIL import Image

from common.errors import UnsupportedInput
from image_stego import (
    StegoError,
    decrypt_packet,
    encrypt_packet,
    fourier_capacity,
    generate_key,
    hide_fourier,
    recover_fourier,
)
from image_stego.crypto import MIN_PACKET_SIZE
from image_stego.visuals import build_visuals

INDEX = Path(__file__).with_name("index.html")
MAX_TEXT_BYTES = 128 * 1024
MAX_IMAGE_REQUEST = 24 * 1024 * 1024
MAX_IMAGE_PIXELS = 4_194_304
MAX_IMAGE_SIDE = 4096


def read_png(encoded):
    if not isinstance(encoded, str):
        raise ValueError("Choose a PNG image.")
    try:
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS or max(image.size) > MAX_IMAGE_SIDE:
                raise ValueError("Fourier mode supports up to 4 megapixels and 4096 pixels on either side.")
            if getattr(image, "is_animated", False):
                raise ValueError("Choose a still PNG for Fourier mode.")
            if "A" in image.getbands() or "transparency" in image.info:
                if image.convert("RGBA").getchannel("A").getextrema()[0] != 255:
                    raise ValueError("Choose an opaque PNG for Fourier mode.")
            return np.asarray(image.convert("RGB"), dtype=np.uint8)
    except (binascii.Error, Image.DecompressionBombError, OSError) as error:
        raise ValueError("Choose a valid PNG image.") from error


def hide_image(data):
    message = data.get("message")
    if not isinstance(message, str) or not message:
        raise ValueError("Enter a message to hide.")
    plaintext = message.encode("utf-8")
    cover = read_png(data.get("image"))
    limit = max(0, fourier_capacity(cover) - MIN_PACKET_SIZE)
    if len(plaintext) > limit:
        raise ValueError(f"This image can fit {limit} message bytes in Fourier mode. Choose a larger image or shorten the message.")
    key = generate_key()
    packet = encrypt_packet(plaintext, key)
    stego = hide_fourier(cover, packet)
    output = io.BytesIO()
    Image.fromarray(stego).save(output, format="PNG")
    return {
        "image": base64.b64encode(output.getvalue()).decode("ascii"),
        "key": key.hex(),
        "visuals": build_visuals(cover, stego, packet, "fourier"),
    }


def recover_image(data):
    key = data.get("key")
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", key):
        raise ValueError("Paste the 64-character hexadecimal Fourier recovery key.")
    stego = read_png(data.get("image"))
    message = decrypt_packet(recover_fourier(stego), bytes.fromhex(key)).decode("utf-8")
    return {"message": message}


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
        if self.path == "/api/analyze-text":
            content_type, limit = "application/octet-stream", MAX_TEXT_BYTES
        elif self.path in ("/api/fourier/hide", "/api/fourier/recover"):
            content_type, limit = "application/json", MAX_IMAGE_REQUEST
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
            return
        if self.headers.get_content_type() != content_type:
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": f"Send the request as {content_type}."})
            return

        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if size < 0:
            self._json(HTTPStatus.LENGTH_REQUIRED, {"error": "A valid Content-Length is required."})
            return
        if size > limit:
            message = "Use up to 128 KiB of text." if self.path == "/api/analyze-text" else "Choose a smaller PNG."
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": message})
            return

        body = self.rfile.read(size)
        if len(body) != size:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "The upload was incomplete."})
            return
        if self.path == "/api/analyze-text":
            self._analyze_text(body)
        else:
            self._fourier(body)

    def _fourier(self, body):
        try:
            data = json.loads(body)
        except (UnicodeError, json.JSONDecodeError):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "The request must contain valid JSON."})
            return
        if not isinstance(data, dict):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "The request must contain a JSON object."})
            return
        try:
            operation = hide_image if self.path == "/api/fourier/hide" else recover_image
            result = operation(data)
        except (StegoError, ValueError) as error:
            self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)})
            return
        self._json(HTTPStatus.OK, result)

    def _analyze_text(self, raw_text):
        from text_analysis import analyze_text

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

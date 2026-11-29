"""Serve Steg Relay's local image and text tools."""

from __future__ import annotations

import argparse
import base64
import binascii
import io
import json
import hmac
import os
import re
import socket
import ssl
import ipaddress
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie, CookieError
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, quote

import numpy as np
from PIL import Image

from diffusion_channel import GenerationBusy, GenerationConfig, GenerationUnavailable, generate_png
from diffusion_channel import MAX_MESSAGE_BYTES as DIFFUSION_MESSAGE_BYTES
from common.errors import StegError as TextStegError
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
from image_analysis import analyze_image, read_image as read_analysis_image
from relay_accounts import AccountStore, AccountError, MAX_ATTACHMENT_BYTES, SESSION_SECONDS

INDEX = Path(__file__).with_name("index.html")
MAX_TEXT_BYTES = 128 * 1024
MAX_TEXT_REQUEST = 8 * MAX_TEXT_BYTES  # Allow for JSON escaping.
MAX_TEXT_MESSAGE_BYTES = 255 - MIN_PACKET_SIZE  # The compact text frame holds up to 255 bytes.
FOCUSED_ANALYSIS_MODES = {"invisible", "whitespace", "mixed-script"}
MAX_ANALYSIS_FINDINGS = 24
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


def read_key(data):
    key = data.get("key")
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", key):
        raise ValueError("Paste the 64-character hexadecimal recovery key.")
    return bytes.fromhex(key)


def recover_image(data):
    key = read_key(data)
    stego = read_png(data.get("image"))
    message = decrypt_packet(recover_fourier(stego), key).decode("utf-8")
    return {"message": message}


def hide_text(data):
    from text_analysis.encoders import get_encoder

    cover, message = data.get("cover"), data.get("message")
    if not isinstance(cover, str) or not cover.strip():
        raise ValueError("Paste some cover text or use the sample first.")
    if not isinstance(message, str) or not message:
        raise ValueError("Enter a message to hide.")
    plaintext = message.encode("utf-8")
    if len(plaintext) > MAX_TEXT_MESSAGE_BYTES:
        raise ValueError(f"Text mode holds up to {MAX_TEXT_MESSAGE_BYTES} message bytes.")
    if len(cover.encode("utf-8")) > MAX_TEXT_BYTES:
        raise ValueError("Use a shorter cover text. The exported file can be up to 128 KiB.")

    key = generate_key()
    packet = encrypt_packet(plaintext, key)
    text = get_encoder("zero_width_binary").encode(cover, packet).text
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise ValueError("Use a shorter cover text. The exported file can be up to 128 KiB.")
    return {"text": text, "key": key.hex()}


def recover_text(data):
    from text_analysis.encoders import get_encoder

    key = read_key(data)
    text = data.get("text")
    if not isinstance(text, str) or not text or len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise ValueError("Choose the original nonempty UTF-8 text file, up to 128 KiB.")
    packet = get_encoder("zero_width_binary").decode(text)
    return {"message": decrypt_packet(packet, key).decode("utf-8")}


def describe_special(character):
    reason = (
        "Common use: " + character.benign_reason.replace("_", " ")
        if character.benign_reason
        else "No matching rule for common use"
    )
    return {
        "message": f"{character.codepoint} {character.name} · {reason}",
        "location": {"line": character.line, "col": character.col, "context": character.context},
    }


def inspect_text_focus(raw_text, mode):
    from text_analysis import TextEvidence, inspect_text
    from text_analysis.unicode_tables import INVISIBLE_CATEGORIES

    report = inspect_text(TextEvidence.from_bytes(raw_text))
    if mode == "invisible":
        matches = [item for item in report.specials if item.category in INVISIBLE_CATEGORIES]
        matches.sort(key=lambda item: item.benign_reason is not None)
        findings = [describe_special(item) for item in matches[:MAX_ANALYSIS_FINDINGS]]
        metrics = [
            ("Invisible characters", len(matches)),
            ("Unexplained by common-use rules", report.patterns["unexplained_invisible"]),
            ("Longest unexplained run", report.patterns["longest_run"]),
        ]
        empty = "No invisible characters were found by this check."
    elif mode == "whitespace":
        matches = [item for item in report.specials if item.category == "unusual_space"]
        findings = [describe_special(item) for item in matches[:MAX_ANALYSIS_FINDINGS]]
        spacing = report.spacing
        endings = " · ".join(f"{name.upper()} {count}" for name, count in spacing["line_endings"].items())
        metrics = [
            ("Lines with trailing whitespace", spacing["lines_with_trailing_whitespace"]),
            ("Trailing lines with tabs", spacing["trailing_with_tabs"]),
            ("Extra space gaps inside sentences", spacing["multi_space_mid_sentence"]),
            ("Extra space gaps after punctuation", spacing["multi_space_after_sentence"]),
            ("Non-ASCII spaces", len(matches)),
            ("Possible Markdown line breaks", spacing["markdown_hard_breaks"]),
            ("Line endings", endings),
        ]
        empty = "No non-ASCII spaces to list. The counts above include ordinary spaces and tabs."
    else:
        matches = report.mixed_script_words
        findings = [
            {
                "message": f"{item['word'][:72]} · {', '.join(item['scripts'])}",
                "location": {
                    "offset": item["offset"],
                    "context": "Look-alike code points: " + ", ".join(dict.fromkeys(item["confusables"][:8]))
                    if item["confusables"] else "",
                },
            }
            for item in matches[:MAX_ANALYSIS_FINDINGS]
        ]
        metrics = [("Words mixing Latin, Cyrillic, or Greek", len(matches))]
        empty = "No words mixing these scripts were found."

    return {
        "mode": mode,
        "focus": {"metrics": metrics, "findings": findings, "total": len(matches), "empty": empty},
        "warnings": [],
    }


def generate_image(data):
    if set(data) - {"seed", "steps"}:
        raise ValueError("Generation accepts only a seed and step count.")
    png, metadata = generate_png(data.get("seed", 42), GenerationConfig(steps=data.get("steps", 50)))
    return {"image": base64.b64encode(png).decode("ascii"), "metadata": metadata}


def diffusion_hide(data):
    from diffusion_channel import hide_message
    from diffusion_channel.noise_stego import encode_png

    if set(data) - {"message"}:
        raise ValueError("Diffusion hiding accepts only a message.")
    message = data.get("message")
    if not isinstance(message, str) or not message:
        raise ValueError("Enter a message to hide.")
    plaintext = message.encode("utf-8")
    if len(plaintext) > DIFFUSION_MESSAGE_BYTES:
        raise ValueError(f"The diffusion noise channel holds up to {DIFFUSION_MESSAGE_BYTES} UTF-8 bytes. This message has {len(plaintext)}.")
    key = generate_key()
    result = hide_message(plaintext, key)
    return {
        "image": base64.b64encode(encode_png(result.image)).decode("ascii"),
        "key": key.hex(),
        "metadata": result.metadata,
    }


def diffusion_lsb_hide(data):
    from diffusion_channel import lsb_pipeline
    from diffusion_channel.noise_stego import encode_png

    if set(data) - {"message", "image"}:
        raise ValueError("Diffusion + LSB accepts a carrier image and a message.")
    message = data.get("message")
    if not isinstance(message, str) or not message:
        raise ValueError("Enter a message to hide.")
    key = generate_key()
    result = lsb_pipeline.hide_message(read_png(data.get("image")), message.encode("utf-8"), key)
    return {"image": base64.b64encode(encode_png(result.image)).decode("ascii"),
            "key": key.hex(), "metadata": result.metadata}


def diffusion_lsb_reveal(data):
    from diffusion_channel import lsb_pipeline

    message = lsb_pipeline.reveal_message(read_png(data.get("image")), read_key(data))
    return {"message": message.decode("utf-8"), "method": "diffusion+lsb"}


def diffusion_reveal(data):
    from diffusion_channel.layered import open_image

    key = read_key(data)
    image = read_png(data.get("image"))
    method, message = open_image(image, key)
    try:
        return {"message": message.decode("utf-8"), "method": method}
    except UnicodeDecodeError as error:
        raise ValueError("The recovered message is not valid UTF-8 text.") from error


def layered_hide(data):
    from diffusion_channel.layered import MAX_MESSAGE_BYTES, hide_layered
    from diffusion_channel.noise_stego import encode_png

    if set(data) - {"message"}:
        raise ValueError("Layered hiding accepts only a message.")
    message = data.get("message")
    if not isinstance(message, str) or not message:
        raise ValueError("Enter a message to hide.")
    plaintext = message.encode("utf-8")
    if len(plaintext) > MAX_MESSAGE_BYTES:
        raise ValueError(f"Layered mode holds up to {MAX_MESSAGE_BYTES} UTF-8 bytes. This message has {len(plaintext)}.")
    key = generate_key()
    result = hide_layered(plaintext, key)
    return {
        "image": base64.b64encode(encode_png(result.image)).decode("ascii"),
        "key": key.hex(),
        "metadata": result.metadata,
    }


def diffusion_detect(data):
    from diffusion_channel import detect

    if set(data) - {"image", "key"}:
        raise ValueError("Diffusion detection accepts an image and an optional key.")
    key = read_key(data) if data.get("key") else None
    return detect(read_png(data.get("image")), key)


def read_hd_key(data):
    """HD keys name their model, e.g. ``hd-face:<64 hex>``; the subject is authenticated too."""
    from diffusion_channel import hd_stego

    key = data.get("key")
    if not isinstance(key, str):
        raise ValueError("Paste the full HD recovery key, for example hd-bedroom: followed by 64 hexadecimal characters.")
    return hd_stego.parse_key(key)


def diffusion_hd_hide(data):
    from diffusion_channel import hd_stego

    if set(data) - {"message", "subject"}:
        raise ValueError("HD diffusion hiding accepts a message and a subject.")
    message = data.get("message")
    subject = data.get("subject", hd_stego.DEFAULT_SUBJECT)
    if not isinstance(message, str) or not message:
        raise ValueError("Enter a message to hide.")
    if subject not in hd_stego.SUBJECTS:
        raise ValueError("Choose bedroom, face or church.")
    plaintext = message.encode("utf-8")
    if len(plaintext) > hd_stego.MAX_MESSAGE_BYTES:
        raise ValueError(f"HD diffusion holds up to {hd_stego.MAX_MESSAGE_BYTES} UTF-8 bytes. This message has {len(plaintext)}.")
    key = generate_key()
    result = hd_stego.hide_message(plaintext, key, subject)
    return {
        "image": base64.b64encode(hd_stego.encode_png(result.image)).decode("ascii"),
        "key": hd_stego.format_key(subject, key),
        "metadata": result.metadata,
    }


def diffusion_hd_reveal(data):
    from diffusion_channel import hd_stego

    subject, key = read_hd_key(data)
    message = hd_stego.reveal_message(read_png(data.get("image")), key, subject)
    try:
        return {"message": message.decode("utf-8"), "method": "diffusion-hd", "subject": subject}
    except UnicodeDecodeError as error:
        raise ValueError("The recovered message is not valid UTF-8 text.") from error


def diffusion_hd_detect(data):
    from diffusion_channel import hd_stego

    if set(data) - {"image", "key", "subject"}:
        raise ValueError("HD detection accepts an image, an optional key and a subject.")
    if data.get("key"):
        subject, key = read_hd_key(data)
    else:
        subject, key = data.get("subject", hd_stego.DEFAULT_SUBJECT), None
        if subject not in hd_stego.SUBJECTS:
            raise ValueError("Choose bedroom, face or church.")
    return hd_stego.detect(read_png(data.get("image")), key, subject)


def inspect_image(data):
    if set(data) - {"image"}:
        raise ValueError("Image analysis accepts only an image.")
    encoded = data.get("image")
    if not isinstance(encoded, str):
        raise ValueError("Choose an image to analyze.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except binascii.Error as error:
        raise ValueError("Choose a valid image file.") from error
    image, source_format = read_analysis_image(raw)
    result = analyze_image(image, source_format=source_format)
    result.details["source_format"] = source_format
    return result.to_dict()


TRANSFER_ROUTES = {
    "/api/image/analyze": (inspect_image, 32 * 1024 * 1024 + 4096, "Choose an image up to 24 MiB."),
    "/api/carrier/generate": (generate_image, 2048, "Use a smaller generation request."),
    "/api/diffusion/hide": (diffusion_hide, 4096, "Use a shorter message."),
    "/api/diffusion-lsb/hide": (diffusion_lsb_hide, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/diffusion-lsb/reveal": (diffusion_lsb_reveal, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/diffusion/reveal": (diffusion_reveal, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/layered/hide": (layered_hide, 4096, "Use a shorter message."),
    "/api/diffusion-hd/hide": (diffusion_hd_hide, 4096, "Use a shorter message."),
    "/api/diffusion-hd/reveal": (diffusion_hd_reveal, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/diffusion-hd/detect": (diffusion_hd_detect, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/diffusion/detect": (diffusion_detect, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/fourier/hide": (hide_image, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/fourier/recover": (recover_image, MAX_IMAGE_REQUEST, "Choose a smaller PNG."),
    "/api/text/hide": (hide_text, MAX_TEXT_REQUEST, "Use up to 128 KiB of text."),
    "/api/text/recover": (recover_text, MAX_TEXT_REQUEST, "Use up to 128 KiB of text."),
}


class RelayHandler(BaseHTTPRequestHandler):
    accounts: AccountStore

    def _respond(self, status, content_type, body, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, data, headers=()):
        body = json.dumps(data, ensure_ascii=True, allow_nan=False).encode("utf-8")
        self._respond(status, "application/json; charset=utf-8", body, headers)

    def _session(self, required=True, csrf=False):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            pass
        token = cookie["lackrypt_session"].value if "lackrypt_session" in cookie else ""
        session = self.accounts.session(token)
        if required and not session:
            raise AccountError("Please sign in to continue.", 401)
        if csrf and session and not hmac.compare_digest(self.headers.get("X-CSRF-Token", "").encode("utf-8"), session["csrf"].encode("ascii")):
            raise AccountError("Your session could not be verified. Refresh the page.", 403)
        return token, session

    def _check_origin(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        origins = getattr(self.server, "allowed_origins", {
            f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}",
        })
        if host not in {urlsplit(value).netloc for value in origins}:
            raise AccountError("Open Lackrypt through a configured server address.", 403)
        origin = self.headers.get("Origin")
        if origin and (origin not in origins or urlsplit(origin).netloc != host):
            raise AccountError("Cross-site requests are not supported.", 403)
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise AccountError("Cross-site requests are not supported.", 403)

    def _cookie(self, token, clear=False):
        secure = isinstance(self.connection, ssl.SSLSocket) or (
            "https://" + self.headers.get("Host", "") in getattr(self.server, "allowed_origins", set())
        )
        suffix = "; Secure" if secure else ""
        return [("Set-Cookie", f"lackrypt_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={0 if clear else SESSION_SECONDS}{suffix}")]

    def _account_get(self, path, query):
        self._check_origin()
        if path == "/api/account/me":
            _, session = self._session(required=False)
            if session:
                self.accounts.touch(session["user"]["id"])
            self._json(HTTPStatus.OK, {"authenticated": bool(session), **(session or {})})
            return
        _, session = self._session()
        user_id = session["user"]["id"]
        self.accounts.touch(user_id)
        if path == "/api/account/progress":
            result = {"progress": self.accounts.get_progress(user_id)}
        elif path == "/api/chat/directory":
            result = {"people": self.accounts.directory(user_id)}
        elif path == "/api/chat/status":
            result = self.accounts.status(user_id, query.get("with", [""])[0])
        elif path == "/api/chat/gallery":
            result = {"images": self.accounts.gallery(user_id)}
        elif path == "/api/chat/people":
            result = {"users": self.accounts.people(user_id, query.get("q", [""])[0])}
        elif path == "/api/chat/conversations":
            result = {"conversations": self.accounts.conversations(user_id)}
        elif path == "/api/chat/messages":
            try:
                after = int(query["after"][0]) if "after" in query else None
                before = int(query["before"][0]) if "before" in query else None
                if any(value is not None and value > 2**63 - 1 for value in (after, before)):
                    raise ValueError
            except ValueError as error:
                raise AccountError("Invalid message cursor.") from error
            result = self.accounts.thread(user_id, query.get("with", [""])[0], after, before)
        elif re.fullmatch(r"/api/chat/files/[0-9]{1,18}", path):
            name, mime, raw = self.accounts.attachment(user_id, int(path.rsplit("/", 1)[1]))
            disposition = "inline" if query.get("preview") == ["1"] and mime.startswith("image/") else "attachment"
            self._respond(HTTPStatus.OK, mime, raw, [("Content-Disposition", disposition + "; filename*=UTF-8''" + quote(name, safe=""))])
            return
        else:
            raise AccountError("Endpoint not found.", 404)
        self._json(HTTPStatus.OK, result)

    @staticmethod
    def _chat_attachment(value):
        if value is None:
            return None
        if not isinstance(value, dict) or set(value) != {"name", "data"} or not isinstance(value["data"], str):
            raise AccountError("Choose a valid attachment.")
        try:
            raw = base64.b64decode(value["data"], validate=True)
        except (ValueError, binascii.Error) as error:
            raise AccountError("Choose a valid attachment.") from error
        if not 0 < len(raw) <= MAX_ATTACHMENT_BYTES:
            raise AccountError("Choose a file up to 12 MiB.")
        name = value["name"]
        if not isinstance(name, str):
            raise AccountError("Choose a named file.")
        if name.lower().endswith(".txt"):
            if len(raw) > MAX_TEXT_BYTES:
                raise AccountError("Choose a TXT file up to 128 KiB.")
            try:
                raw.decode("utf-8", errors="strict")
            except UnicodeDecodeError as error:
                raise AccountError("Choose a UTF-8 TXT file.") from error
            mime = "text/plain"
        else:
            try:
                with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as image:
                    if image.width * image.height > MAX_IMAGE_PIXELS or max(image.size) > MAX_IMAGE_SIDE or getattr(image, "is_animated", False):
                        raise AccountError("Choose a still image up to 4 megapixels and 4096 pixels per side.")
                    expected = {"PNG": ("image/png", {".png"}), "JPEG": ("image/jpeg", {".jpg", ".jpeg"}), "WEBP": ("image/webp", {".webp"})}[image.format]
                    if Path(name).suffix.lower() not in expected[1]:
                        raise AccountError("The file extension must match its image format.")
                    mime = expected[0]
                    image.verify()
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
                raise AccountError("Choose a valid PNG, JPEG, WebP, or TXT file.") from error
        return name, mime, raw

    def _account_post(self, path):
        self._check_origin()
        public = path in {"/api/account/register", "/api/account/login"}
        token, session = self._session(required=not public, csrf=not public)
        if public and self.headers.get("X-Lackrypt-Client") != "web":
            raise AccountError("Please use the Lackrypt sign-in form.", 403)
        if self.headers.get_content_type() != "application/json":
            raise AccountError("Send JSON.", 415)
        try:
            size = int(self.headers.get("Content-Length", "-1"))
        except ValueError as error:
            raise AccountError("A valid Content-Length is required.", 411) from error
        limit = 16 * 1024 * 1024 + 4096 if path == "/api/chat/send" else 8192
        if size < 0 or size > limit:
            raise AccountError("Choose a file up to 12 MiB and a message up to 4,000 characters.", 413)
        raw = self.rfile.read(size)
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeError) as error:
            raise AccountError("Send valid JSON.") from error
        if len(raw) != size or not isinstance(data, dict):
            raise AccountError("Send a complete JSON object.")
        try:
            json.dumps(data, ensure_ascii=False).encode("utf-8")
        except UnicodeError as error:
            raise AccountError("Use valid Unicode text.") from error
        client = self.client_address[0]
        if path == "/api/account/register":
            token, session = self.accounts.register(data.get("username"), data.get("password"), data.get("display_name"), client=client)
            self._json(HTTPStatus.CREATED, {"authenticated": True, **session}, self._cookie(token))
        elif path == "/api/account/login":
            token, session = self.accounts.login(data.get("username"), data.get("password"), client=client)
            self._json(HTTPStatus.OK, {"authenticated": True, **session}, self._cookie(token))
        elif path == "/api/account/logout":
            self.accounts.logout(token)
            self._json(HTTPStatus.OK, {"authenticated": False}, self._cookie("", clear=True))
        elif path == "/api/account/progress":
            self._json(HTTPStatus.OK, {"progress": self.accounts.set_progress(session["user"]["id"], data)})
        elif path == "/api/chat/typing":
            self.accounts.set_typing(session["user"]["id"], data.get("recipient_id"), bool(data.get("active", True)))
            self._json(HTTPStatus.OK, {"ok": True})
        elif path == "/api/chat/read":
            self.accounts.mark_read(session["user"]["id"], data.get("peer_id"), data.get("last_id"))
            self._json(HTTPStatus.OK, {"ok": True})
        elif path == "/api/chat/send":
            self.accounts.touch(session["user"]["id"])
            attachment = self._chat_attachment(data.get("attachment"))
            result = self.accounts.send(session["user"]["id"], data.get("recipient_id"), data.get("text", ""), attachment)
            self._json(HTTPStatus.CREATED, {"message": result})
        else:
            raise AccountError("Endpoint not found.", 404)

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == "/api/health":
            self._json(HTTPStatus.OK, {"service": "lackrypt", "status": "ready", "version": "shared-workspace-v3"})
            return
        if parsed.path.startswith(("/api/account/", "/api/chat/")):
            try:
                self._account_get(parsed.path, parse_qs(parsed.query))
            except AccountError as error:
                self._json(error.status, {"error": str(error)})
            return
        assets = {"/accounts.js": ("accounts.js", "application/javascript; charset=utf-8"),
                  "/login.js": ("login.js", "application/javascript; charset=utf-8"),
                  "/accounts.css": ("accounts.css", "text/css; charset=utf-8"),
                  "/theme.css": ("theme.css", "text/css; charset=utf-8"),
                  "/hud.js": ("hud.js", "application/javascript; charset=utf-8"),
                  "/caesar.js": ("caesar.js", "application/javascript; charset=utf-8"),
                  "/ascii3d.js": ("ascii3d.js", "application/javascript; charset=utf-8"),
                  "/landing.js": ("landing.js", "application/javascript; charset=utf-8"),
                  "/landing.css": ("landing.css", "text/css; charset=utf-8"),
                  "/course.js": ("course.js", "application/javascript; charset=utf-8"),
                  "/tour.js": ("tour.js", "application/javascript; charset=utf-8")}
        if parsed.path in assets:
            name, mime = assets[parsed.path]
            self._respond(HTTPStatus.OK, mime, INDEX.with_name(name).read_bytes())
            return
        if parsed.path in {"/", "/index.html", "/app", "/login"}:
            try:
                self._check_origin()
                _, session = self._session(required=False)
            except AccountError as error:
                self._json(error.status, {"error": str(error)})
                return
            if parsed.path == "/" and not session:
                self._respond(HTTPStatus.OK, "text/html; charset=utf-8", INDEX.with_name("landing.html").read_bytes())
                return
            if parsed.path in {"/", "/index.html"}:
                self._respond(HTTPStatus.SEE_OTHER, "text/plain", b"Continue", [("Location", "/app" if session else "/login")])
                return
            if parsed.path == "/app" and not session:
                self._respond(HTTPStatus.SEE_OTHER, "text/plain", b"Sign in", [("Location", "/login")])
                return
            page = INDEX.with_name("login.html") if parsed.path == "/login" else INDEX
            self._respond(HTTPStatus.OK, "text/html; charset=utf-8", page.read_bytes())
            return
        if parsed.path not in ("/", "/index.html"):
            self._json(HTTPStatus.NOT_FOUND, {"error": "Page not found."})
            return
        self._respond(HTTPStatus.OK, "text/html; charset=utf-8", INDEX.read_bytes())

    def do_POST(self):
        if self.path.startswith(("/api/account/", "/api/chat/")):
            try:
                self._account_post(self.path)
            except AccountError as error:
                self._json(error.status, {"error": str(error)})
            return
        try:
            self._check_origin()
            self._session(csrf=True)
        except AccountError as error:
            self._json(error.status, {"error": str(error)})
            return
        route = TRANSFER_ROUTES.get(self.path)
        if route:
            operation, limit, too_large = route
            content_type = "application/json"
        elif self.path == "/api/analyze-text":
            content_type, limit, too_large = "application/octet-stream", MAX_TEXT_BYTES, "Use up to 128 KiB of text."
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
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": too_large})
            return

        body = self.rfile.read(size)
        if len(body) != size:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "The upload was incomplete."})
            return
        try:
            if route:
                self._transfer(operation, body)
            else:
                self._analyze_text(body)
        except ModuleNotFoundError as error:
            if (error.name or "").split(".")[0] not in {"sklearn", "scipy", "joblib", "narwhals", "threadpoolctl"}:
                raise
            self._json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Text tools need the project dependencies. Install them and restart Steg Relay."},
            )

    def _transfer(self, operation, body):
        try:
            data = json.loads(body)
        except (UnicodeError, json.JSONDecodeError):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "The request must contain valid JSON."})
            return
        if not isinstance(data, dict):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "The request must contain a JSON object."})
            return
        try:
            result = operation(data)
        except GenerationBusy as error:
            self._json(HTTPStatus.TOO_MANY_REQUESTS, {"error": str(error)})
            return
        except GenerationUnavailable as error:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)})
            return
        except (StegoError, TextStegError, ValueError) as error:
            self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)})
            return
        self._json(HTTPStatus.OK, result)

    def _analyze_text(self, raw_text):
        from text_analysis import analyze_text

        mode = self.headers.get("X-Analysis-Mode", "full")
        if mode not in FOCUSED_ANALYSIS_MODES | {"full", "linguistic"}:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Choose a supported text analysis method."})
            return
        try:
            if mode in FOCUSED_ANALYSIS_MODES:
                self._json(HTTPStatus.OK, inspect_text_focus(raw_text, mode))
                return
            result = analyze_text(raw_text)
        except UnsupportedInput as error:
            self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)})
            return

        paths = {
            name: {key: path[key] for key in ("decision", "score", "threshold", "evidence", "warnings")}
            for name, path in result.details.get("paths", {}).items()
        }
        if mode == "linguistic":
            linguistic = paths.get("linguistic")
            self._json(
                HTTPStatus.OK,
                {
                    "mode": mode,
                    "decision": linguistic["decision"] if linguistic else "not_applicable",
                    "warnings": linguistic["warnings"] if linguistic else result.warnings,
                    "paths": {"linguistic": linguistic},
                },
            )
        else:
            self._json(
                HTTPStatus.OK,
                {"mode": mode, "decision": result.decision, "warnings": result.warnings, "paths": paths},
            )


def lan_addresses():
    addresses = {item[4][0] for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    return sorted(address for address in addresses if not ipaddress.ip_address(address).is_loopback)


def lan_certificate(directory, addresses):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    directory.mkdir(parents=True, exist_ok=True)
    cert, key = directory / "lan-cert.pem", directory / "lan-key.pem"
    names = [x509.DNSName("localhost"), *(x509.IPAddress(ipaddress.ip_address(address))
                                           for address in {"127.0.0.1", *addresses})]
    now = datetime.now(timezone.utc)
    if cert.exists() and key.exists():
        previous = x509.load_pem_x509_certificate(cert.read_bytes())
        existing = previous.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        expiry = getattr(previous, "not_valid_after_utc", None) or previous.not_valid_after.replace(tzinfo=timezone.utc)
        if all(name in existing for name in names) and expiry > now + timedelta(days=1):
            return cert, key
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Lackrypt LAN demo")])
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(private_key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=30))
                   .add_extension(x509.SubjectAlternativeName(names), critical=False)
                   .sign(private_key, hashes.SHA256()))
    key.write_bytes(private_key.private_bytes(serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return cert, key


def public_origin(value):
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise argparse.ArgumentTypeError("Use a complete HTTP(S) origin, such as https://demo.example.com.")
    try:
        parsed.port
    except ValueError as error:
        raise argparse.ArgumentTypeError("Invalid server port.") from error
    return parsed.scheme + "://" + parsed.netloc.lower()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--lan", action="store_true", help="Listen on the LAN using an automatically generated HTTPS certificate")
    parser.add_argument("--public-url", action="append", type=public_origin, default=[], help="Additional exact origin for a reverse proxy or tunnel")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    args = parser.parse_args()
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("Supply both --tls-cert and --tls-key.")
    data_dir = Path(os.environ.get("LACKRYPT_DATA_DIR", str(INDEX.parent.parent / "data" / "local")))
    RelayHandler.accounts = AccountStore(data_dir / "lackrypt.sqlite3")
    host = "0.0.0.0" if args.lan else args.host
    addresses = lan_addresses() if host == "0.0.0.0" else [host]
    if args.lan and not args.tls_cert:
        args.tls_cert, args.tls_key = lan_certificate(data_dir / "tls", addresses)
    scheme = "https" if args.tls_cert else "http"
    with ThreadingHTTPServer((host, args.port), RelayHandler) as server:
        server.allowed_origins = {f"{scheme}://{address}:{server.server_port}"
                                  for address in {"127.0.0.1", "localhost", *addresses}}
        server.allowed_origins.update(args.public_url)
        if args.tls_cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(args.tls_cert, args.tls_key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        for origin in sorted(server.allowed_origins):
            print(f"Lackrypt is available at {origin}/", flush=True)
        if args.lan:
            print("LAN certificate is self-signed. Trust the certificate on each device for the demo.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

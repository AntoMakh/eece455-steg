"""Local demonstration UI. Run with: python -m image_stego.web"""

import base64
import io

import numpy as np
from flask import Flask, render_template_string, request
from PIL import Image, UnidentifiedImageError

from . import (StegoError, decrypt_packet, encrypt_packet, generate_key,
               hide_fourier, hide_lsb, recover_fourier, recover_lsb)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EECE 455 · Image steganography</title><style>
body{margin:0;background:#f4f3ed;color:#142a2a;font:16px/1.5 system-ui,sans-serif}
main{max-width:900px;margin:45px auto;padding:0 20px}h1{font-size:2.5rem;line-height:1.15;margin:.3rem 0}
.eyebrow{color:#327c72;text-transform:uppercase;font-size:.75rem;letter-spacing:.16em;font-weight:700}
.lead{max-width:650px;color:#49605c}.grid{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:30px}
section{background:#fff;padding:26px;border:1px solid #d9e2dd;border-radius:14px;box-shadow:0 8px 30px #18372b0b}
h2{margin:0 0 12px}label{display:block;font-weight:600;margin:17px 0 6px}input,textarea,select{box-sizing:border-box;width:100%;font:inherit;padding:10px;border:1px solid #aabeb6;border-radius:7px;background:#fff}
textarea{min-height:100px;resize:vertical}button,.download{display:inline-block;margin-top:20px;background:#176b60;color:#fff;border:0;border-radius:7px;padding:11px 18px;font:inherit;font-weight:700;cursor:pointer;text-decoration:none}
.result{margin-top:24px;padding:20px;background:#e7f4ee;border-radius:10px;overflow-wrap:anywhere}.error{background:#fce9e5;color:#822c22}
code{display:block;padding:12px;background:#fff;border-radius:6px;overflow-wrap:anywhere}small{color:#526762}
@media(max-width:700px){.grid{grid-template-columns:1fr}main{margin:25px auto}h1{font-size:2rem}}
</style></head><body><main><div class="eyebrow">EECE 455 · Demonstration</div>
<h1>Hide a message in an image.</h1><p class="lead">Encrypt a message, embed its packet in an RGB image, and recover it from the downloaded PNG. Keep the displayed AES key separately.</p>
<div class="grid"><section><h2>Hide</h2><form method="post" action="/hide" enctype="multipart/form-data">
<label for="hide-image">Cover image</label><input id="hide-image" type="file" name="image" accept="image/*" required>
<label for="message">Secret message</label><textarea id="message" name="message" required></textarea>
<label for="hide-method">Method</label><select id="hide-method" name="method"><option value="fourier">Fourier (FFT)</option><option value="lsb">LSB baseline</option></select>
<button>Encrypt and hide</button></form></section>
<section><h2>Recover</h2><form method="post" action="/recover" enctype="multipart/form-data">
<label for="recover-image">Stego PNG</label><input id="recover-image" type="file" name="image" accept="image/png" required>
<label for="key">AES key (64 hex characters)</label><input id="key" name="key" autocomplete="off" required>
<label for="recover-method">Method</label><select id="recover-method" name="method"><option value="fourier">Fourier (FFT)</option><option value="lsb">LSB baseline</option></select>
<button>Recover message</button></form></section></div>
{% if error %}<div class="result error" role="alert">{{ error }}</div>{% endif %}
{% if key %}<div class="result"><strong>Save this AES key separately:</strong><code>{{ key }}</code>
<a class="download" download="stego.png" href="data:image/png;base64,{{ png }}">Download stego PNG</a>
<p><small>The key is shown only on this page. It is not embedded in the image.</small></p></div>{% endif %}
{% if message is not none %}<div class="result"><strong>Recovered message</strong><p style="white-space:pre-wrap">{{ message }}</p></div>{% endif %}
</main></body></html>"""


def _image() -> np.ndarray:
    upload = request.files.get("image")
    if not upload or not upload.filename:
        raise ValueError("Choose an image")
    try:
        with Image.open(upload.stream) as source:
            if source.format not in ("PNG", "JPEG", "WEBP", "BMP", "TIFF"):
                raise ValueError("Unsupported image format")
            return np.asarray(source.convert("RGB"))
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Could not read the image") from exc


def _method():
    value = request.form.get("method")
    if value == "fourier":
        return hide_fourier, recover_fourier
    if value == "lsb":
        return hide_lsb, recover_lsb
    raise ValueError("Choose a supported method")


@app.get("/")
def index():
    return render_template_string(PAGE, message=None)


@app.post("/hide")
def hide():
    try:
        image = _image()
        hide_fn, _ = _method()
        message = request.form.get("message", "").encode("utf-8")
        key = generate_key()
        stego = hide_fn(image, encrypt_packet(message, key))
        buffer = io.BytesIO()
        Image.fromarray(stego, "RGB").save(buffer, "PNG")
        return render_template_string(PAGE, key=key.hex(), png=base64.b64encode(buffer.getvalue()).decode(), message=None)
    except (StegoError, ValueError) as exc:
        return render_template_string(PAGE, error=str(exc), message=None), 400


@app.post("/recover")
def recover():
    try:
        image = _image()
        _, recover_fn = _method()
        try:
            key = bytes.fromhex(request.form.get("key", ""))
        except ValueError as exc:
            raise ValueError("AES key must be hexadecimal") from exc
        message = decrypt_packet(recover_fn(image), key).decode("utf-8")
        return render_template_string(PAGE, message=message)
    except (StegoError, ValueError, UnicodeDecodeError) as exc:
        return render_template_string(PAGE, error=str(exc), message=None), 400


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)

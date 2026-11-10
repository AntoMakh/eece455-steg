"""Local demonstration UI. Run with: python -m image_stego.web"""

import base64
import io

import numpy as np
from flask import Flask, render_template_string, request
from PIL import Image, UnidentifiedImageError

from . import (StegoError, decrypt_packet, encrypt_packet, generate_key,
               hide_fourier, hide_lsb, recover_fourier, recover_lsb)
from .visuals import build_visuals

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EECE 455 · Image steganography lab</title><style>
:root{--ink:#173239;--muted:#60777a;--accent:#087f70;--line:#d7e1df;--paper:#f7f9f7;--dark:#0c252d}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:1120px;margin:auto;padding:0 30px 80px}.top{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--line);padding:20px 0}
.brand{font-weight:800;letter-spacing:.02em}.brand span{color:var(--accent)}.top nav{display:flex;gap:26px}.top a{color:var(--ink);text-decoration:none;font-size:.91rem}
.intro{padding:55px 0 40px;max-width:720px}.eyebrow{color:var(--accent);text-transform:uppercase;font-size:.74rem;letter-spacing:.17em;font-weight:800}
h1{font-size:clamp(2.4rem,5vw,4.5rem);line-height:1.06;letter-spacing:-.055em;margin:13px 0 20px}h2{font-size:1.65rem;letter-spacing:-.035em;margin:0 0 6px}h3{font-size:1.05rem;margin:0 0 4px}
p{margin:7px 0;color:var(--muted)}.workspace{display:grid;grid-template-columns:1fr 1fr;gap:40px;border-top:1px solid var(--line);padding:34px 0 50px}
.workspace form{display:grid;align-content:start}.workspace article+article{border-left:1px solid var(--line);padding-left:40px}label{font-weight:650;font-size:.9rem;margin:19px 0 7px}
input,textarea,select{width:100%;font:inherit;border:1px solid #bdd0cb;border-radius:7px;background:#fff;padding:11px;color:var(--ink)}textarea{min-height:104px;resize:vertical}
button,.download{display:inline-flex;align-items:center;justify-content:center;background:var(--accent);color:white;border:0;border-radius:7px;padding:12px 19px;margin-top:22px;font:inherit;font-weight:700;cursor:pointer;text-decoration:none;width:max-content;transition:transform .18s,background .18s}
button:hover,.download:hover{transform:translateY(-2px);background:#056d60}button:focus-visible,.download:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible{outline:3px solid #8cdec9;outline-offset:2px}
.notice{border-left:4px solid var(--accent);background:#e9f4ef;padding:18px 22px;margin:0 0 30px}.notice.error{border-color:#bb5143;background:#fcece8;color:#8d332c}
.result-head{display:flex;align-items:end;justify-content:space-between;gap:20px;border-top:1px solid var(--line);padding-top:33px}.result-head p{max-width:620px}
.key-panel{display:flex;align-items:center;gap:25px;margin:25px 0 38px;padding:21px 24px;background:#e5f2ed;border-radius:10px}.key-panel>div{min-width:0;flex:1}.key-panel strong{display:block;margin-bottom:7px}
code{display:block;word-break:break-all;font:13px/1.5 ui-monospace,SFMono-Regular,Consolas,monospace}.key-panel .download{margin:0;white-space:nowrap}
.stats{display:flex;gap:34px;flex-wrap:wrap;padding:15px 0 25px;border-bottom:1px solid var(--line)}.stats strong{display:block;font-size:1.38rem;letter-spacing:-.03em}.stats span{color:var(--muted);font-size:.83rem}
.section-title{display:flex;align-items:baseline;justify-content:space-between;gap:20px;margin:43px 0 19px}.section-title p{max-width:590px}
.compare{position:relative;overflow:hidden;background:var(--dark);border-radius:10px;height:min(56vw,540px)}.compare img{position:absolute;width:100%;height:100%;object-fit:contain;inset:0}
.compare .after{clip-path:inset(0 50% 0 0)}.compare .divider{position:absolute;top:0;bottom:0;left:50%;width:2px;background:white;box-shadow:0 0 9px #0008}
.compare .tag{position:absolute;top:16px;background:#0c252dd9;color:white;border-radius:4px;padding:5px 9px;font-size:.75rem;letter-spacing:.04em;text-transform:uppercase}.compare .tag.left{left:16px}.compare .tag.right{right:16px}
.compare input{position:absolute;bottom:18px;left:7%;width:86%;accent-color:#fff;cursor:ew-resize}.compare input:focus-visible{outline:2px solid white}
.viz-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px}.viz-grid.two{grid-template-columns:repeat(2,minmax(0,1fr))}
figure{margin:0;min-width:0}figure img{display:block;width:100%;aspect-ratio:1;object-fit:contain;background:var(--dark);border-radius:7px}figcaption{padding:11px 1px 0}figcaption strong{display:block;font-size:.89rem}figcaption span{color:var(--muted);font-size:.81rem;line-height:1.4;display:block;margin-top:2px}
.detail{display:grid;grid-template-columns:minmax(0,1fr) minmax(220px,360px);gap:38px;align-items:start;border-top:1px solid var(--line);margin-top:40px;padding-top:34px}.detail figure img{image-rendering:pixelated}
.bitstream{word-break:break-all;letter-spacing:.17em;line-height:2.2;color:var(--accent);font-size:.86rem;background:#e5f2ed;padding:13px 15px;border-radius:6px}
.detail p{max-width:570px}.recovered{white-space:pre-wrap;color:var(--ink);font-size:1.2rem;margin-top:16px}
@media(max-width:730px){main{padding:0 18px 60px}.top nav{gap:14px}.intro{padding:38px 0 28px}.workspace{grid-template-columns:1fr;gap:25px}.workspace article+article{border-left:0;border-top:1px solid var(--line);padding:29px 0 0}.result-head,.section-title{display:block}.key-panel{display:block}.key-panel .download{margin-top:17px}.compare{height:56vw;min-height:250px}.viz-grid,.viz-grid.two{grid-template-columns:1fr 1fr}.detail{grid-template-columns:1fr}}
@media(max-width:480px){.viz-grid,.viz-grid.two{grid-template-columns:1fr}.stats{gap:18px}.stats>div{min-width:42%}.compare{height:75vw}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}button,.download{transition:none}}
</style></head><body><main>
<header class="top"><div class="brand">EECE <span>455</span> / Image lab</div><nav><a href="#hide">Hide</a><a href="#recover">Recover</a>{% if viz %}<a href="#visualization">Visualize</a>{% endif %}</nav></header>
<div class="intro"><div class="eyebrow">Steganography demonstration</div><h1>See where the message goes.</h1><p>Encrypt text, place its packet in an image, and inspect what changed. Download the PNG to recover the exact message.</p></div>
<div class="workspace"><article id="hide"><h2>Hide a message</h2><p>Use an image at least 512 × 512 for the Fourier method.</p><form method="post" action="/hide" enctype="multipart/form-data">
<label for="hide-image">Cover image</label><input id="hide-image" type="file" name="image" accept="image/*" required>
<label for="message">Secret message</label><textarea id="message" name="message" required></textarea>
<label for="hide-method">Embedding method</label><select id="hide-method" name="method"><option value="fourier">Fourier (FFT)</option><option value="lsb">LSB baseline</option></select>
<button>Encrypt and hide</button></form></article>
<article id="recover"><h2>Recover a message</h2><p>Use the downloaded PNG and its separate AES key.</p><form method="post" action="/recover" enctype="multipart/form-data">
<label for="recover-image">Stego PNG</label><input id="recover-image" type="file" name="image" accept="image/png" required>
<label for="key">AES key · 64 hex characters</label><input id="key" name="key" autocomplete="off" required>
<label for="recover-method">Embedding method</label><select id="recover-method" name="method"><option value="fourier">Fourier (FFT)</option><option value="lsb">LSB baseline</option></select>
<button>Recover message</button></form></article></div>
{% if error %}<div class="notice error" role="alert">{{ error }}</div>{% endif %}
{% if message is not none %}<div class="notice" id="recovered-result" role="status"><strong>Recovered message</strong><div class="recovered">{{ message }}</div></div>{% endif %}
{% if viz %}<div id="visualization" class="result-head"><div><div class="eyebrow">Embedding complete · {{ 'Fourier' if viz.method == 'fourier' else 'LSB' }}</div><h2>Before and after</h2><p>Move the slider to compare the uploaded cover with the stego image. All analysis below comes from these two images.</p></div></div>
<div class="key-panel"><div><strong>Keep this AES key separately</strong><code>{{ key }}</code><p>The key is not embedded in this PNG.</p></div><a class="download" download="stego.png" href="data:image/png;base64,{{ png }}">Download stego PNG ↓</a></div>
<div class="stats"><div><strong>{{ viz.packet_bytes }} B</strong><span>encrypted packet</span></div><div><strong>{{ viz.used_units }}</strong><span>{{ 'FFT blocks used' if viz.method == 'fourier' else 'RGB channel slots used' }}</span></div><div><strong>{{ viz.changed_pixels }} / {{ viz.total_pixels }}</strong><span>pixels with changed values</span></div></div>
<div class="section-title"><div><h2>Image comparison</h2><p>The cover and output retain the same dimensions. The difference view amplifies small pixel changes so they can be seen.</p></div></div>
<div class="compare" id="compare"><img src="{{ viz.cover }}" alt="Original cover image"><img class="after" src="{{ viz.stego }}" alt="Stego image after embedding"><div class="divider"></div><span class="tag left">Stego</span><span class="tag right">Cover</span><input type="range" min="0" max="100" value="50" aria-label="Reveal stego image compared with cover image"></div>
<div class="section-title"><h2>{{ 'Fourier spectrum' if viz.method == 'fourier' else 'LSB bit plane' }}</h2><p>{% if viz.method == 'fourier' %}Blue-channel FFT magnitude from the top-left {{ viz.fft_crop }} image region. Before and after share one brightness scale; the change view uses its own scale.{% else %}A close view of the first {{ viz.displayed_slots }} RGB channel slots, ordered row by row. Light cells are 1 bits; dark cells are 0 bits.{% endif %}</p></div>
{% if viz.method == 'fourier' %}<div class="viz-grid">
<figure><img src="{{ viz.spectrum_before }}" alt="Fourier magnitude spectrum before embedding"><figcaption><strong>01 / Cover spectrum</strong><span>Frequency content of the uploaded image.</span></figcaption></figure>
<figure><img src="{{ viz.spectrum_after }}" alt="Fourier magnitude spectrum after embedding"><figcaption><strong>02 / Stego spectrum</strong><span>Frequency content after the encrypted packet was embedded.</span></figcaption></figure>
<figure><img src="{{ viz.spectrum_delta }}" alt="Magnitude of change between Fourier transforms"><figcaption><strong>03 / Spectral change</strong><span>Amplified magnitude of the difference between the two complex FFTs.</span></figcaption></figure></div>
{% else %}<div class="viz-grid">
<figure><img src="{{ viz.lsb_before }}" alt="Least significant bits before embedding"><figcaption><strong>01 / Cover bits</strong><span>Original least significant bits in RGB order.</span></figcaption></figure>
<figure><img src="{{ viz.lsb_after }}" alt="Least significant bits after embedding"><figcaption><strong>02 / Stego bits</strong><span>Bits after writing the encrypted packet.</span></figcaption></figure>
<figure><img src="{{ viz.lsb_changed }}" alt="Changed least significant bit cells"><figcaption><strong>03 / Changed bits</strong><span>Light cells mark slots whose bit flipped.</span></figcaption></figure></div>{% endif %}
<div class="detail"><div><div class="eyebrow">Where the data sits</div><h2>{{ 'Embedded FFT blocks' if viz.method == 'fourier' else 'Changed pixels' }}</h2>
{% if viz.method == 'fourier' %}<p>Each small square represents one 8 × 8 image block. Teal means an embedded 0; amber means an embedded 1. Dark squares are unused. Three consecutive blocks carry each bit.</p>
<figure><img src="{{ viz.footprint }}" alt="Map of Fourier blocks carrying encrypted packet bits"><figcaption><span>{{ viz.used_units }} of {{ viz.available_units }} blocks carry the framed packet.</span></figcaption></figure>
{% else %}<p>The first {{ viz.displayed_pixels }} image pixels, arranged in reading order as a square grid. Light cells changed by one channel value; dark cells did not change.</p>
<figure><img src="{{ viz.lsb_pixel_changes }}" alt="First image pixels marked where LSB embedding changed a value"></figure>{% endif %}</div>
<aside><div class="eyebrow">Our data</div><h2>Encrypted packet</h2><p>The message was encrypted with AES-GCM before embedding. These {{ viz.cipher_bit_count }} ciphertext bits are a sample; they are not the readable message or the key.</p><div class="bitstream" aria-label="Ciphertext bit sample">{{ viz.cipher_bits }}</div><p>The {{ viz.packet_bytes }}-byte packet includes encryption overhead. The image also holds an 8-byte frame. The AES key stays outside the image.</p>
{% if viz.method == 'fourier' %}<p>The image-space difference is also available below. It highlights changed pixels, while the block map shows reserved data locations.</p><figure><img src="{{ viz.change }}" alt="Amplified map of pixels changed by Fourier embedding"><figcaption><span>Pixel difference, amplified up to {{ viz.diff_scale }} levels.</span></figcaption></figure>{% endif %}</aside></div>{% endif %}
</main><script>const compare=document.getElementById('compare');if(compare){const slider=compare.querySelector('input');const after=compare.querySelector('.after');const divider=compare.querySelector('.divider');slider.addEventListener('input',()=>{const value=Number(slider.value);after.style.clipPath='inset(0 '+(100-value)+'% 0 0)';divider.style.left=value+'%';});}window.addEventListener('load',()=>{const result=document.getElementById('visualization')||document.getElementById('recovered-result');if(result)result.scrollIntoView({behavior:'auto',block:'start'});});</script></body></html>"""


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
        packet = encrypt_packet(message, key)
        stego = hide_fn(image, packet)
        viz = build_visuals(image, stego, packet, request.form["method"])
        buffer = io.BytesIO()
        Image.fromarray(stego, "RGB").save(buffer, "PNG")
        return render_template_string(PAGE, key=key.hex(), png=base64.b64encode(buffer.getvalue()).decode(), viz=viz, message=None)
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

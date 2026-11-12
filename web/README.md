# Lackrypt

From the repository root, with Python 3.10 or later:

```sh
python -m pip install -e .
python web/server.py
```

Open `http://127.0.0.1:8000/`.
Use the sidebar to switch between **Sender**, **Receiver**, **Text analysis**, and **Image analysis**.
**Hide sidebar** and **Show sidebar** save your preference in this browser.

## Choose or generate a carrier

The sender accepts PNG, JPEG, and WebP images up to 24 MB and 4 megapixels,
with at most 4096 pixels per side. It converts the image to an opaque PNG,
filling transparent areas with white. Always send the exported stego PNG.

For Lea's diffusion baseline, install the optional dependencies with
`python -m pip install -e ".[diffusion]"`, restart the server, and select
**Generate image**. The CPU model generates at 32 pixels and exports at
512 pixels before embedding. See [diffusion setup](../docs/diffusion_channel.md)
for the pinned model, first-run download, runtime, and limitations.

## Hide and recover in a PNG

On the **Sender** page, choose **Fourier · frequency domain**, pick an opaque PNG
or use the built-in sample, then enter a short UTF-8 message. A 512 × 512
carrier holds up to 129 message bytes. Fourier mode supports still PNGs up to
4,194,304 pixels and up to 4096 pixels per side.

Download the original stego PNG and share its 64-character hexadecimal key
separately. On the **Receiver** page, upload that file and paste the key. Lackrypt
recognizes the key format and runs the corresponding extractor. The
Fourier PNG and key also work with Charbel's standalone image steganography
demo. The sender view shows the cover/stego slider, FFT spectra, amplified
pixel differences and the embedding block map.

The **LSB baseline** keeps its original PNG and key format and works in the
standalone HTML. Fourier, text file embedding, and text analysis run on the
local Python server.

## Hide and recover in a text file

On the **Sender** page, choose **Text file · zero-width encoding**. Paste ordinary
cover text or use the sample, enter a secret message, and click **Hide in text**.
The text encoder embeds Charbel's AES-GCM packet using zero-width characters.
It supports up to 222 message bytes in a UTF-8 file of up to 128 KiB.

Download the original `steg-relay.txt` and share the 64-character hexadecimal
key separately. On the **Receiver** page, upload the original text file and paste
that key. Keep the original file because editing it may remove the zero-width
characters. **Text analysis** is a separate check for evidence of hiding.

## Text analysis

Select **Text analysis**. Paste text, upload the
original UTF-8 file, or use **Try a sample**. Uploading the original file preserves
its bytes, including its byte order mark, invisible characters and line endings.
The server accepts up to 128 KiB per check and runs on the local machine.
Run a **Full scan** or check for invisible characters, whitespace and line
endings, look-alike letters, or English word choice.

The page reports the character and linguistic decisions, scores and thresholds
separately. It shows evidence and any available line, column and context. The
linguistic detector is advisory and may be inapplicable, for example for a short
sample. The server uses the repository's existing text-analysis configuration and
its checked-in linguistic model. See [text analysis](../docs/text_analysis.md)
for the detector design, limitations and evaluation.

## Image analysis

Select **Image analysis** and upload an original PNG, JPEG, or WebP. The page
reports recognized packet framing, statistical measurements, and an
experimental learned score separately. Analysis uses the original pixels.
The learned model is advisory and has a limited resized-image benchmark.
See [image analysis](../docs/image_analysis.md) for methods, held-out results,
and applicability. Use **Receiver** with the recovery key to decrypt a message.


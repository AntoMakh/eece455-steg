# Steg Relay

From the repository root, with Python 3.10 or later:

```sh
python -m pip install -e .
python web/server.py
```

Open `http://127.0.0.1:8000/`.

## Hide and recover in a PNG

In **Hide message**, choose **Fourier � frequency domain**, pick an opaque PNG
or use the built-in sample, then enter a short UTF-8 message. A 512 x 512
carrier holds up to 129 message bytes. Fourier mode supports still PNGs up to
4,194,304 pixels and up to 4096 pixels per side.

Download the original stego PNG and share its 64-character hexadecimal key
separately. In **Recover message**, upload that file and paste the key. Steg
Relay recognizes the key format and runs the corresponding extractor. The
Fourier PNG and key also work with Charbel's standalone image steganography
demo. The sender view shows the cover/stego slider, FFT spectra, amplified
pixel differences and the embedding block map.

The **LSB baseline** keeps its original PNG and key format and works in the
standalone HTML. Fourier and Analyze text run on the local Python server.

## Analyze text

Select **Analyze text**. Paste text, upload the
original UTF-8 file, or use **Try a sample**. Uploading the original file preserves
its bytes, including its byte order mark, invisible characters and line endings.
The server accepts up to 128 KiB per check and runs on the local machine.

The page reports the character and linguistic decisions, scores and thresholds
separately. It shows evidence and any available line, column and context. The
linguistic detector is advisory and may be inapplicable, for example for a short
sample. The server uses the repository's existing text-analysis configuration and
its checked-in linguistic model. See [text analysis](../docs/text_analysis.md)
for the detector design, limitations and evaluation.


# EECE 455 - Detecting Steganography

The `image_stego` package implements AES-GCM packet encryption, LSB and Fourier image embedding, a local Flask demonstration, sample generation, tests and a benchmark. See [the image steganography guide](docs/image_stego.md).

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
python -m image_stego.web
```

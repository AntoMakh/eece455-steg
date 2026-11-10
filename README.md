# EECE 455 - Detecting Steganography

## Layout

| Path | Owner | Status |
|---|---|---|
| `src/common/` | shared (Charbel: packets/crypto, Karen: manifests) | `DetectionResult`, typed failures, manifest + split rules |
| `src/text_analysis/` | Karen | character + linguistic text steganalysis - see [docs/text_analysis.md](docs/text_analysis.md) |
| `src/image_stego/` | Charbel | encrypted image embedding and recovery � see [docs/image_stego.md](docs/image_stego.md) |
| `src/diffusion_channel/`, `src/image_analysis/` | Lea, Antonio | to come |
| `web/` | Steg Relay | PNG Hide and Recover plus Analyze text � see [web/README.md](web/README.md) |

## Setup

```bash
pip install -e .[dev]
python -m pytest
```

Data format and split rules for all subsystems: [docs/data_specification.md](docs/data_specification.md).

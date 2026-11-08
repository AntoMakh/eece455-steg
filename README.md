# EECE 455 - Detecting Steganography

## Layout

| Path | Owner | Status |
|---|---|---|
| `src/common/` | shared (Charbel: packets/crypto, Karen: manifests) | `DetectionResult`, typed failures, manifest + split rules |
| `src/text_analysis/` | Karen | character + linguistic text steganalysis — see [docs/text_analysis.md](docs/text_analysis.md) |
| `src/image_stego/`, `src/diffusion_channel/`, `src/image_analysis/` | Charbel, Lea, Antonio | to come |

## Setup

```bash
pip install -e .[dev]
python -m pytest
```

Data format and split rules for all subsystems: [docs/data_specification.md](docs/data_specification.md).

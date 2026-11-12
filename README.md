# EECE 455 - Detecting Steganography

## Layout

| Path | Owner | Status |
|---|---|---|
| `src/common/` | shared (Charbel: packets/crypto, Karen: manifests) | `DetectionResult`, typed failures, manifest + split rules |
| `src/text_analysis/` | Karen | character + linguistic text steganalysis — see [docs/text_analysis.md](docs/text_analysis.md) |
| `src/image_stego/` | Charbel | encrypted image embedding and recovery · see [docs/image_stego.md](docs/image_stego.md) |
| `src/diffusion_channel/` | Lea | CPU diffusion carrier generation and provenance; see [generation setup](docs/diffusion_channel.md) |
| `src/image_analysis/` | Antonio | packet-format inspection, statistical observations, and an experimental learned baseline; see [image analysis](docs/image_analysis.md) |
| `src/relay_accounts/` | shared website | local accounts, sessions, and private conversations; see [accounts and chat](docs/accounts_chat.md) |
| `web/` | Lackrypt | account-based Sender, Receiver, analysis tools, and private chat; see [web/README.md](web/README.md) |

## Setup

```bash
pip install -e .[dev]
python -m pytest
```

Data format and split rules for all subsystems: [docs/data_specification.md](docs/data_specification.md).

# EECE 455 - Detecting Steganography

Lackrypt is a local website for hiding and recovering messages in images and text, and for examining those files for signs of steganography. Both Sender and Receiver can use the analysis tools. Those tools accept the original file without a recovery key.

## Run the website

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python web/server.py
```

Open [Lackrypt on localhost](http://127.0.0.1:8000/) and create a local account. See the [website guide](web/README.md) for a walkthrough and the optional diffusion setup. Charbel's standalone image demo remains available with `python -m image_stego.web`.

The checked-in linguistic model was fitted with scikit-learn 1.9.0. Use that version when reproducing the text analysis results.

## Layout

| Path | Owner | Status |
|---|---|---|
| `src/common/` | shared | `DetectionResult`, typed failures, manifest and split rules |
| `src/text_analysis/` | Karen | character + linguistic text steganalysis — see [docs/text_analysis.md](docs/text_analysis.md) |
| `src/image_stego/` | Charbel | encrypted image embedding and recovery · see [docs/image_stego.md](docs/image_stego.md) |
| `src/diffusion_channel/` | Lea | CPU diffusion carrier generation, and messages hidden in the diffusion model's starting noise (hide, reveal, detect); see [diffusion channel](docs/diffusion_channel.md), and the photorealistic 256 x 256 [HD mode](docs/diffusion_hd.md) |
| `src/image_analysis/` | Antonio | packet-format inspection, statistical observations, and an experimental learned baseline; see [image analysis](docs/image_analysis.md) |
| `src/relay_accounts/` | shared website | local accounts, sessions, and private conversations; see [accounts and chat](docs/accounts_chat.md) |
| `web/` | Lackrypt | landing page, Learn course, Studio, Chats, Gallery, Analyze, and Caesar the guide; see [web/README.md](web/README.md) and [interface design](docs/interface.md) |

Data format and split rules for all subsystems: [docs/data_specification.md](docs/data_specification.md).

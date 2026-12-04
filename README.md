# EECE 455 - Detecting Steganography

Lackrypt is a local website for hiding and recovering messages in images and text, and for examining those files for signs of steganography. Both Sender and Receiver can use the analysis tools. Those tools accept the original file without a recovery key.

## Install and start Lackrypt

Use **Python 3.12** and a current browser. [Download the repository ZIP](https://github.com/AntoMakh/eece455-steg/archive/refs/heads/main.zip) and extract it, or clone the repository with Git. Open a terminal in the folder containing `pyproject.toml`.

The commands below install the full demo, including CPU diffusion. Internet access is needed for installation and for the first use of each diffusion model. The bundled text analysis model was trained with scikit-learn 1.9.0, which these commands install.

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[diffusion]" "scikit-learn==1.9.0"
.\.venv\Scripts\python.exe web/server.py
```

**macOS or Linux**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[diffusion]" "scikit-learn==1.9.0"
.venv/bin/python web/server.py
```

Keep the server terminal open and visit [http://127.0.0.1:8000/](http://127.0.0.1:8000/). Choose **Create account**, then pass the Learn quiz (6 of 8 correct) to unlock the workspace. The first lesson includes the birthday attack lab. Press **Ctrl+C** in the terminal to stop the server. If port 8000 is in use, append `--port 8001` to the server command and open [http://127.0.0.1:8001/](http://127.0.0.1:8001/).

If ONNX Runtime is unavailable on your computer, replace `".[diffusion]"` with `.` in the install command. Learn, the LSB and Fourier image modes, text hiding, image and text analysis, Chats, and Gallery work without diffusion.

## Try the demo

1. In **Studio → Hide**, choose **LSB baseline** and **Use sample image**. Hide `meet at noon`, download the stego PNG, and copy its key. Select **Analyze cover and stego** to compare the images. In **Studio → Reveal**, upload the downloaded PNG and paste the key to recover the message. Repeat with **Fourier · frequency domain** to see the spectrum and pixel comparisons.
2. In **Studio → Hide**, choose **Text file · zero-width encoding** and **Use sample text**. Hide the same message. Upload the exported TXT to **Analyze → Text analysis**, then use **Reveal** with its key. To see a linguistic score as well, run a full text scan on the [longer English sample](tests/fixtures/text/cover_plain_en.txt). Use the original downloaded files for recovery.
3. To try **Chats** and **Gallery**, create a second local account in a private browser window or another profile using the same URL. Pass the quiz there too. Use **Send in chat** on a Studio export, then send its key with **Insert key**. The recipient can open the original attachment in Reveal or Analyze.
4. For diffusion, first try **Diffusion noise** with the same short message, then try **Diffusion HD** with one subject. Each mode creates its own image. Download each PNG and use its matching key in **Reveal**. The [website guide](web/README.md#diffusion-modes) also covers generated carriers, Diffusion + LSB, Diffusion + Fourier, and the diffusion noise check.

The first standard diffusion request downloads about **143 MB**. HD downloads about **455 MB per subject** and may take several minutes per image on CPU. Leave about **1.5 GB** of disk space for the checkpoints if you plan to try all three HD subjects and standard diffusion. Run the modes you plan to demonstrate once ahead of time on the same computer so the checkpoints are cached. See the [website guide](web/README.md#diffusion-modes) for setup without Internet access.

### Optional verification

Using the same virtual environment, install `.[dev]` and run `python -m pytest -q`. The checks use a stand-in diffusion model and do not download checkpoints. The browser regression test also requires the `browser-benchmark` extra and a system Chromium installation.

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

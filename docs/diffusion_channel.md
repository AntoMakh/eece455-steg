# Diffusion channel

Lea owns `src/diffusion_channel/`. It has two independent features that share
one pinned model:

1. **Carrier generation** makes an ordinary image for the existing LSB and
   Fourier embedding (below).
2. **Noise-channel steganography** hides the message in the model's starting
   noise, so the generated image itself carries it. It does not use Fourier
   or LSB. See [noise-channel steganography](#noise-channel-steganography).

A third mode, **layered**, combines the noise channel with Charbel's Fourier
method. See [layered mode](#layered-mode-diffusion--fourier).

Recovery keys are shared separately in every case.

## First runnable baseline

The CPU implementation uses the Apache-2.0 pretrained checkpoint
[`google/ddpm-cifar10-32`](https://huggingface.co/google/ddpm-cifar10-32), pinned to
revision `267b167dc01f0e4e61923ea244e8b988f84deb80`. Its DDPM-trained UNet runs
with deterministic DDIM sampling. It is unconditional, so generation uses a
seed and a step count, with an empty prompt in the shared Python interface.

### Inference backend

Inference runs on **ONNX Runtime** by default (`src/diffusion_channel/backend.py`).
PyTorch alone is larger than the 500 MB Python function limit on Vercel's free
plan, while ONNX Runtime is a few tens of megabytes. The repository ships only
the network graph (`resources/ddpm_cifar10_32_unet.onnx`, about 400 KB). Its
293 weight tensors are external-data references to byte ranges inside the
checkpoint's own `diffusion_pytorch_model.safetensors`. That file (143 MB) is
downloaded once from the pinned Hugging Face revision, needs no account or API
key, is checked against SHA-256
`1558dbe3fb093b0857d473e376b711eeda1b186c557be5e85b3a56300cd49f0f`, and is
cached. `experiments/diffusion/export_onnx.py` regenerates the graph. It maps
the checkpoint's legacy attention names (`query`, `key`, `value`,
`proj_attn`) and verifies every linked tensor byte for byte.

On this machine, ONNX Runtime matched the PyTorch UNet to within 1.3e-6 and
took 36 ms per network call instead of 61 ms. Images hidden with the PyTorch
backend revealed correctly with ONNX Runtime (6 of 6). With one CPU core,
revealing took about 5.3 s. Set `LACKRYPT_DIFFUSION_BACKEND=torch` (with the
`diffusion-torch` extra) to use PyTorch and diffusers instead.

The model produces **32 x 32** images. This baseline resizes them to **512 x
512** with Lanczos resampling **before embedding** so the Fourier packet has
usable capacity. The larger export does not add generated detail. This is a
low-resolution integration baseline. Prompt-conditioned generation is a later
extension with its own model and resource requirements.

## Install and run

From the repository root, using Python 3.10 or later,

```sh
python -m pip install -e ".[diffusion]"
python -m diffusion_channel --seed 42 --steps 50 --output carrier.png
python web/server.py
```

The first model load downloads the 143 MB weights file. The model is then
kept in memory for later website requests. The default cache is
`.cache/lackrypt-model/` inside the checkout, or the system temporary
directory when the checkout is read-only, as on serverless hosts. Set
`LACKRYPT_MODEL_CACHE` to choose another directory.
`LACKRYPT_DIFFUSION_THREADS` sets the number of inference threads. The default
is the number of cores the process may use, at most 4.

For an offline setup, set `LACKRYPT_DIFFUSION_MODEL_PATH` to a directory that
holds the pinned `diffusion_pytorch_model.safetensors`. Its checksum is
verified.

In the **Sender** page, choose **Generate image**. The resulting image appears
in the carrier preview and feeds the existing LSB or Fourier encryption flow.
Then enter a short message, export the stego PNG, and open it in **Receiver**
with its recovery key. Uploaded PNG, JPEG, and WebP images use that same flow.

## API and failure behavior

```python
from diffusion_channel import GenerationConfig, generate_carrier

image = generate_carrier("", seed=42, config=GenerationConfig(steps=50))
# image.shape == (512, 512, 3), image.dtype == numpy.uint8
```

`POST /api/carrier/generate` accepts a JSON object with `seed` and `steps`.
It returns a base64 PNG and generation metadata. Seeds range from 0 through
4294967295. Step counts range from 10 through 100. Invalid requests return
422, missing dependencies or unavailable model files return 503, and an
overlapping generation request returns 429. A lock protects the shared
scheduler and random generator from concurrent use. Other website operations
remain available while generation runs.

The CLI writes a PNG atomically and prints its SHA-256 and metadata. PNG
metadata records model revision, seed, scheduler, native and exported sizes,
resampling, inference backend and version, device, and duration. Under ONNX Runtime,
starting noise comes from NumPy's `default_rng(seed)`, so a seed gives a
different image than it did under the earlier diffusers pipeline. Set
`LACKRYPT_DIFFUSION_BACKEND=torch` to use that original pipeline and torch
seeding, for example to regenerate the carriers behind
`experiments/results/lsb_fourier_diffusion_transfer.json`. Exact pixel reproducibility
should be checked within the same software and hardware environment.

## Evaluation handoff

Use grouped prompts/seeds or source IDs to separate training, validation, and
test data. Create clean and stego pairs from the same saved carrier. Measure
exact message recovery after PNG reload, payload size, PSNR/SSIM, generation
runtime, and blind detection separately. Strip or balance metadata and file
naming conventions across labels to avoid detection shortcuts. CLI provenance
is for experiment records.

Higher-resolution and prompt-conditioned models can replace this baseline
after their resource use and embedding compatibility have been measured.

## Noise-channel steganography

A diffusion model turns random Gaussian noise into an image. Here the sender
chooses that noise: the encrypted message sets the signs of its frequency
coefficients. With deterministic DDIM sampling (eta = 0), the noise maps to one
image. The receiver runs DDIM backwards (inversion) to estimate the noise and
reads the message with the key. No cover image is involved.

### Hide, reveal, detect

```sh
python -m diffusion_channel hide --message "meet at noon" --output stego.png
python -m diffusion_channel reveal --image stego.png --key <64 hex characters>
python -m diffusion_channel detect --image stego.png [--key <64 hex characters>]
```

```python
from diffusion_channel import hide_message, reveal_message, detect

result = hide_message(b"meet at noon", key)        # key: 32 random bytes
reveal_message(result.image, key)                   # b"meet at noon"
detect(result.image)                                # keyless statistics
detect(result.image, key)["keyed"]["message_found"] # True
```

| Route | Role | Request | Response |
|---|---|---|---|
| `POST /api/diffusion/hide` | Sender | `message` (up to 23 UTF-8 bytes) | base64 PNG, hex key, metadata |
| `POST /api/diffusion/reveal` | Receiver | `image` (base64 PNG), `key` | `message` |
| `POST /api/diffusion/detect` | either | `image`, optional `key` | keyless statistics, keyed result, summary |

Errors follow the carrier route: invalid input or a wrong key returns 422, a
busy model 429, and missing dependencies or weights 503. All model use shares
one lock with carrier generation.

### How a message becomes noise

1. **Frame.** The message is sealed into a fixed 40-byte frame: an 8-byte
   random salt, 24 bytes of AES-256-CTR ciphertext (a length byte, the message,
   zero padding), and an 8-byte truncated HMAC-SHA256 tag. Encryption and MAC
   keys are derived per salt with HKDF-SHA256 from the 32-byte recovery key.
   The 33-byte AES-GCM packet used elsewhere would leave too little room.
2. **Error correction.** A rate-1/2, constraint-length-7 convolutional code
   (generators 171 and 133 octal) produces 652 coded bits. Each coded bit is
   repeated over about five of the 3,072 noise coefficients (3 × 32 × 32).
3. **Layout.** A key-derived permutation assigns coefficients to coded bits,
   and a key-derived AES-CTR keystream masks every sign. Without the key, the
   signs are indistinguishable from coin flips.
4. **Noise.** Coefficient *i* is `sign_i × |z_i|` with fresh `z_i ~ N(0, 1)`.
   The orthonormal inverse DCT of these coefficients is the starting noise.
   Uniform signs times half-normal magnitudes are exactly standard normal, and
   an orthonormal transform preserves an i.i.d. N(0, I) vector, so the stego
   noise has the same distribution as ordinary starting noise.
5. **Image.** DDIM runs 50 steps from that noise. The 32 × 32 result is saved
   as 8-bit RGB and zoomed 16× with nearest-neighbor blocks to 512 × 512 pixel
   art. Lanczos stretching made blurry, suspicious shapes, and the block zoom
   lets the receiver recover the exact 32-pixel image.

### How the receiver reads it

The receiver averages each 16 × 16 block back to the 32-pixel image, runs 50
DDIM inversion steps, and takes the DCT of the estimated noise. Each
coefficient's value, scaled by a reliability weight for its frequency band
(`resources/llr_weights.json`, refit with
`experiments/diffusion/fit_reliability.py`), is a soft vote for its masked
bit. Votes are summed per coded bit and decoded with a soft-decision Viterbi
decoder. The tag then confirms the key and the frame.

Inversion is approximate. Rounding to 8 bits is the main error source: only
about 76% of raw coefficient signs come back, with low frequencies more
reliable than high ones. The error correction absorbs this for most noise
draws. For the rest, the sender reveals every image before returning it and
retries with fresh noise, up to four draws. A returned PNG is therefore known
to decode on the same software stack.

### Detection

* **With the key**: inversion plus tag verification gives a definite answer.
  A wrong key passes the 64-bit tag with probability 2^-64.
* **Without the key**: `detect` reports statistics of the inverted noise
  (spread, Kolmogorov-Smirnov distance from a Gaussian, fraction of positive
  DCT coefficients, neighbor correlation) and the PSNR between the image and
  its regeneration from that noise. By construction, these statistics are not
  expected to separate stego images from clean images made by the same model.
  The evaluation below confirms this. Regeneration PSNR also failed to separate
  model output from real CIFAR-10 photographs, so it is shown as a measurement,
  not as evidence of origin.

### Evaluation

```sh
python experiments/diffusion/evaluate_noise_stego.py --count 30 \
    --real-dataset .cache/datasets/cifar10-test.parquet \
    --output experiments/results/diffusion_noise_stego.json
```

Results from `experiments/results/diffusion_noise_stego.json` (30 images per
group, seed 455, 4 CPU threads):

| Measure | Result |
|---|---|
| Exact message recovery after PNG reload | 30 / 30 |
| Sender noise draws needed | 1 draw for 29 images, 2 for 1 |
| Wrong-key false positives | 0 / 30 |
| Hide time, after warm-up (PyTorch backend) | about 6.9 s mean (fastest 5.8 s) |
| Reveal time, after warm-up (PyTorch backend) | about 3.2 s mean (fastest 2.9 s) |
| First request (model warm-up) | 217 s hide, 134 s reveal |
| Stego vs clean, keyless logistic model (5-fold AUC) | 0.43 (chance is 0.5) |
| Stego vs clean, best single statistic (AUC either direction) | 0.58 |
| Generated vs real CIFAR-10, regeneration PSNR (AUC) | 0.54 |

With 30 images per group, AUCs between roughly 0.35 and 0.65 are consistent
with chance. A larger run would narrow this. This run used the PyTorch
backend. On ONNX Runtime, hiding took about 4 s and revealing about 2 s with 4
threads, and the decoder weights were refit on ONNX output (76% raw sign
accuracy).

### Layered mode (diffusion + Fourier)

`diffusion_channel.layered` is a separate mode built on top of the plain
noise channel. It does not change the noise channel or Charbel's Fourier code.

1. A fresh 16-byte session secret, prefixed with a 4-byte marker, is hidden
   in the diffusion noise with `hide_message` and the recovery key.
2. The message is encrypted with Charbel's AES-256-GCM packet under a key
   derived from the session secret (HKDF-SHA256), then embedded with
   `hide_fourier` into the same 512-pixel image.
3. The sender re-reads the noise layer from the final image and retries with
   a new session if either layer fails.

Fourier embedding changes one non-DC frequency in each 8 × 8 blue-channel
block. Each 16 × 16 block the diffusion receiver averages contains four whole
8 × 8 blocks, so the noise layer sees only rounding and clipping effects.
Capacity rises from 23 to 129 message bytes. On the real model, three
96-byte messages each round-tripped on the first attempt (about 10 s to hide,
3 s to open). Fourier changes about 60% of pixels by at most one blue level,
which is invisible. However, exported pixel-art blocks are otherwise
perfectly flat, so a detector that checks block flatness would flag layered
images where plain noise-channel images pass. This is the detectability cost
of the extra capacity.

The Sender page offers **Diffusion + Fourier · layered** (`POST
/api/layered/hide`). The Receiver needs no new option: `/api/diffusion/reveal`
reads the noise layer and, when it finds the marker, opens the Fourier layer
too. Its response names the `method`.

```python
from diffusion_channel.layered import hide_layered, open_image

result = hide_layered(b"a longer message, up to 129 bytes", key)
open_image(result.image, key)   # ("diffusion+fourier", b"a longer message, up to 129 bytes")
```

### Blind image detector benchmark

The image detector benchmark scores four groups of 512-pixel PNGs
with the existing frozen LSB and Fourier cutoffs. It uses clean
nearest-neighbor diffusion exports, 16-byte noise-only exports,
32-byte ordinary Fourier exports on the clean diffusion covers, and
32-byte layered exports. It checks exact recovery after reloading each
PNG. The report stores scores and file hashes.

```sh
python experiments/diffusion/evaluate_image_detectors.py --count 12 --output data/generated/diffusion-image-detector-pilot.json
```

The benchmark also measures the fraction of 16 × 16 blocks that vary
in blue while red and green remain flat. This can pick up Fourier changes
inside the pixel art. The ordinary Fourier group tests whether that signal
can identify the diffusion layer independently of the Fourier changes.

| Pilot group | Fourier grid flags | Blue-only block fraction |
| --- | ---: | ---: |
| Clean diffusion | 0/12 | 0% |
| Noise-only hiding | 0/12 | 0% |
| Ordinary Fourier on a diffusion cover | 12/12 | 43.75% |
| Layered diffusion + Fourier | 12/12 | 43.75% |

All 36 stego exports recovered after PNG reload. The blue-block score
was identical for ordinary Fourier and layered exports at this payload
size. It measures evidence of the Fourier layer. The 12 noise-only
exports and their clean controls also had identical blue-block scores.
These results cover one checkpoint and one export size.
[Pilot results](../experiments/results/diffusion_image_detector_pilot.json)

### Held-out noise-only detection

`experiments/diffusion/evaluate_blind_noise.py` compares two logistic
regression models on noise-only hiding. The baseline uses the detector's
existing measurements, including noise spread and regeneration PSNR.
The second model adds correlations and distribution measurements from
the estimated noise and its frequency coefficients.

```sh
python experiments/diffusion/evaluate_blind_noise.py --output data/generated/diffusion-blind-noise-holdout.json
```

The defaults attempt 30 training, 20 validation, and 40 test images per
class with independent random streams. Both classes use the same model
and PNG format. Each decision threshold is set using clean validation
images for at most 5% observed false alarms before the test set is
generated. The report includes held-out recall, false alarms, AUC, and
exact 95% intervals for the flag rates. It records recovery checks and PNG
hashes alongside the features and scores.

| Model | Clean photos flagged | Noise-only messages caught | Test AUC |
| --- | ---: | ---: | ---: |
| Existing noise measurements | 0/40 | 0/40 | 0.628 |
| With additional correlations | 1/40 | 0/40 | 0.498 |

Each cutoff flagged 1 of 20 clean validation images. Neither model caught
a noise-only message at its frozen cutoff. AUC of 0.5 is chance ranking.
All 90 stego exports recovered exactly after PNG reload.
[Held-out results](../experiments/results/diffusion_blind_noise_holdout.json)

### Limitations and next steps

* Capacity is 23 bytes per image. This suits a short note or a key, not long
  text.
* Recovery requires the exact PNG. Resizing, cropping, or lossy compression
  breaks the inversion. Messages are also tied to the pinned checkpoint, step
  count, and 50-step schedule.
* Inversion is deterministic on one machine. Cross-machine floating-point
  differences have not been measured. The sender's self-check runs on the
  server that also serves the receiver.
* An attacker who collects several images made with the **same key** could
  look for coefficient pairs whose signs agree more than chance, because the
  layout depends only on the key. Use a fresh key per image, as the website
  does.
* **256-pixel models (later).** `google/ddpm-church-256` (114M parameters)
  takes about 1.6 s per step on 4 CPU threads. Ten DDIM steps take about 19 s
  to generate and 19 s to invert. In a two-image trial, the lowest 32 × 32
  DCT coefficients recovered 78-86% of signs. This would give far more capacity
  and photographic images, but each message would take about a minute on CPU.

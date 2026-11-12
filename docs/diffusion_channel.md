# Diffusion carrier generation

Lea owns `src/diffusion_channel/`. It generates an ordinary carrier image for
the existing image embedding system. Recovery keys are shared separately.

## First runnable baseline

The CPU implementation uses the Apache-2.0 pretrained checkpoint
[`google/ddpm-cifar10-32`](https://huggingface.co/google/ddpm-cifar10-32), pinned to
revision `267b167dc01f0e4e61923ea244e8b988f84deb80`. Its DDPM-trained UNet runs
with a DDIM scheduler. It is unconditional, so generation uses a seed and a
step count, with an empty prompt in the shared Python interface.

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

The first model load downloads approximately 143 MB of weights in addition to
the optional Python dependencies. CPU generation can take several minutes,
depending on the machine. The model is kept in memory for subsequent website
requests. The default download cache is `.cache/huggingface/` inside the
checkout. Set `LACKRYPT_MODEL_CACHE` to use another cache directory.

For an offline setup, `LACKRYPT_DIFFUSION_MODEL_PATH` can point to a local mirror
containing the pinned checkpoint's `model_index.json`, `config.json`,
`scheduler_config.json`, and `diffusion_pytorch_model.safetensors`. The source
is recorded as a local mirror. Use the model files from the pinned revision.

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
resampling, library versions, device, and duration. Exact pixel reproducibility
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

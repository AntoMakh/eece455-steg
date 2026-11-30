# HD diffusion channel (256 x 256 photos)

The 32 x 32 noise channel works, but its pictures are tiny and blurry: they
look like what they are. HD mode hides the message the same way, in the signs
of a diffusion model's starting noise, using Google's **256 x 256** DDPMs. At
that size the model produces convincing photographs.

It is a separate mode. `noise_stego`, `noise_coding`, the 32 x 32 model and
the [Diffusion + LSB pipeline](diffusion_lsb_pipeline.md) are unchanged.

| | 32 x 32 mode | HD mode |
|---|---|---|
| Model | `google/ddpm-cifar10-32` | `google/ddpm-{bedroom,celebahq,church}-256` |
| Output | 32 x 32, zoomed to 512 as pixel art | 256 x 256, native, no resizing |
| Message | up to 23 bytes | up to **222 bytes** |
| Weights | 143 MB | 455 MB per subject |
| Hide / reveal on 4 CPU cores | ~10 s / ~5 s | ~70 s per draw / ~35 s |

## Subjects

All three checkpoints are unconditional and were trained by Google with the
same UNet (114 M parameters) and the same linear beta schedule.

| Subject | Checkpoint (pinned revision) | SHA-256 of `diffusion_pytorch_model.bin` |
|---|---|---|
| Bedroom | [`google/ddpm-bedroom-256`](https://huggingface.co/google/ddpm-bedroom-256) @ `d6ccd889` | `d0c4c246…b217966a` |
| Face | [`google/ddpm-celebahq-256`](https://huggingface.co/google/ddpm-celebahq-256) @ `cd5c9447` | `efff8971…a292361d` |
| Church | [`google/ddpm-church-256`](https://huggingface.co/google/ddpm-church-256) @ `5a1118b5` | `3111c176…deadd412c` |

The full hashes and revisions are in `src/diffusion_channel/hd_backend.py`.
We also tried `google/ddpm-cat-256`, but its images were not convincing, so it
is not offered.

## How a message travels

1. **Seal.** The message is encrypted into a 64, 128 or 256-byte frame, the
   smallest that fits: a 16-byte random salt, a 2-byte length, the AES-CTR
   ciphertext with zero padding, and a 16-byte truncated HMAC-SHA256 tag. So
   messages of up to 30, 94 or 222 bytes use the three sizes. Keys come from
   the 32-byte recovery key through HKDF. The subject name and frame size are
   covered by the tag, so a reveal with the wrong model fails cleanly.
2. **Protect.** The same K=7, rate-1/2 convolutional code as the 32 x 32
   channel protects the frame. Every frame fills all carriers, so a shorter
   frame is repeated more: about 24, 12 or 6 times per coded bit.
3. **Place.** The carriers are the noise's per-channel orthonormal DCT
   coefficients with `1 <= u + v < 128`: 24,765 low and middle frequencies.
   The model reproduces these signs best, and the DC term is left out. A
   key-derived permutation decides which coefficient carries which repetition,
   and a key-derived keystream flips each sign. Magnitudes are fresh
   `|N(0, 1)|`, so every carrier is still a standard Gaussian. All other
   coefficients are plain Gaussian noise.
4. **Balance the colour.** The three DC coefficients set the photo's overall
   tint. Drawn freely, they sometimes turn a whole picture green or purple. We
   keep their mean and scale their deviations by 0.3. Clean images get exactly
   the same treatment, so this is not a difference between clean and stego
   pictures.
5. **Generate.** 25 deterministic DDIM steps (eta = 0) turn the noise into a
   256 x 256 RGB image, saved as a PNG without text metadata.
6. **Self-check.** The sender reveals every image before returning it. If the
   check fails, it retries with fresh noise (up to 4 draws).
7. **Reveal.** The receiver runs DDIM backwards to estimate the noise, takes
   the carrier coefficients, standardizes them, weights each one by a
   per-frequency reliability fitted on that subject's model, sums the
   repetitions and runs soft-decision Viterbi once per frame size. The tag
   decides which size, if any, holds a message.

The recovery key is shown as `hd-<subject>:<64 hex>`, for example
`hd-face:9f2c…`. The prefix tells the receiver which model to load. It is a
label, not extra secret material. The 32 random bytes are the secret.

## Measured reliability

`experiments/diffusion/hd_capacity.py` collects true and recovered noise for
real generations, fits the per-frequency weights on half of them, and
simulates complete 256-byte frames on the other half.

Ten images per subject, 25 steps, ONNX-equivalent PyTorch UNet; weights fitted
on five images, 50 frames per size simulated on the other five.

| Subject | Carrier signs right | 64-byte frames failed | 128-byte | 256-byte |
|---|---|---|---|---|
| Bedroom | 74.4 % | 0 / 50 | 0 / 50 | 0 / 50 |
| Face | 72.1 % | 0 / 50 | 10 / 50 | 16 / 50 |
| Church | 73.2 % | 0 / 50 | 0 / 50 | 0 / 50 |

Low frequencies come back best (82 to 89 % at `u + v` of 1 to 16 for
bedroom and church) and accuracy falls to about 70 % near the band edge.
The face failures are whole images: about one face in five decodes poorly
at every size above 64 bytes. The sender's retries replace those images, so a
long face message may take two or three draws. Messages of up to 30 bytes
never failed for any subject.

End to end with ONNX Runtime and real PNG files, a 120-byte message in a
bedroom photo and a 76-byte message in a face and a church photo were each
verified on the first draw and revealed correctly by the CLI.

The sender's self-check catches the rare draw that does not decode, so a
returned image always opens with its key.

## Running it

```sh
python -m pip install -e ".[diffusion]"
python -m diffusion_channel.hd_stego hide --subject face --message "meet at noon" --output photo.png
python -m diffusion_channel.hd_stego reveal --image photo.png --key hd-face:<64 hex from hide>
```

In the website's Studio, choose **Diffusion HD · message becomes a 256 px
photo**, pick a subject, and click **Generate stego PNG**. Reveal recognises
`hd-` keys automatically. The Analyze page's diffusion check accepts an `hd-`
key for a definite answer.

For a diffusion check without a recovery key, choose the source model and HD
subject in Analyze first. The image's dimensions cannot identify the subject;
using a different model would produce unrelated noise statistics. With a key,
the model is selected automatically.

The first request for a subject downloads its 455 MB checkpoint from the
pinned Hugging Face revision. No account or API key is needed. Set
`LACKRYPT_HD_MODEL_PATH` to a directory holding
`<subject>/diffusion_pytorch_model.bin` to use local copies; the graph is
written next to them. Only one diffusion request runs at a time, shared with
the 32 x 32 mode.

## ONNX graph without PyTorch

These checkpoints ship only a PyTorch `.bin` file (a zip archive), not
safetensors. `diffusion_channel/torch_zip.py` reads that archive without
PyTorch. A restricted unpickler accepts only the few names a state dict needs
and refuses anything else, so the file cannot run code. The tensor entries
are stored uncompressed, so each tensor is a plain byte range.

`experiments/diffusion/export_onnx_hd.py` exports the UNet once and points
every initializer at its byte range in the `.bin`. The exporter merges
parameters whose values happen to be identical, so the script splits those
aliases back out. All three checkpoints share the same tensor layout, so one
525 KB graph (`resources/ddpm_256_unet.onnx`) serves every subject. ONNX
Runtime matched the PyTorch UNet to within 2e-5 on the face and church
checkpoints.

## Running it on your own computer

HD mode runs locally: each person starts `web/server.py` (or uses the CLI) on
their own machine. The first time a subject is used, that computer downloads
its 455 MB checkpoint from Hugging Face into `.cache/lackrypt-model/hd/<subject>/`
and checks its SHA-256. Later runs reuse the file, and the model stays loaded
while the server runs. Someone who only uses one subject downloads only that
one.

Measured on an idle CPU with ONNX Runtime: 1.4 s per UNet call with 4
threads and 3.9 s with 1 thread, using about 1.5 GB of memory. A hide is 50
calls per draw (generate and self-check) and a reveal is 25, so with 4 threads
a draw takes about 70 s and a reveal about 35 s. A machine with 4 GB of RAM or
more is comfortable.

## Detection

`hd_stego.detect` (the Analyze page's diffusion check) inverts the photo with
the chosen model. With a key it gives a definite answer. Without a key it reports
four statistics of the recovered noise: its spread, the share of positive
carrier signs, the carrier kurtosis, and neighbour correlation.

`experiments/diffusion/evaluate_hd_detection.py` measured this on the real
models. It used 10 clean and 10 stego photos per subject, with stego messages of
20, 80 and 200 bytes, and 60 photos in all. Results:

| | Bedroom | Face | Church | All |
|---|---|---|---|---|
| Right key finds the message (single draw, no retry) | 10 / 10 | 8 / 10 | 9 / 10 | 27 / 30 |
| Wrong key or clean photo reports a message | 0 / 20 | 0 / 20 | 0 / 20 | 0 / 60 |
| AUC, noise spread | 0.49 | 0.49 | 0.43 | 0.49 |
| AUC, positive carrier signs | 0.31 | 0.29 | 0.27 | 0.27 |
| AUC, carrier kurtosis | 0.48 | 0.48 | 0.71 | 0.54 |
| AUC, neighbour correlation | 0.50 | 0.41 | 0.40 | 0.44 |
| All four combined (logistic regression, cross-validated AUC) | 0.48 | 0.63 | 0.59 | 0.59 |

An AUC of 0.5 means chance, and 1.0 (or 0.0) means perfect separation.

- **With the key, detection is definite.** Every stego photo that decoded was
  confirmed, and no wrong key or clean photo was ever reported as holding a
  message. The three photos that missed (in a single draw) are the cases the
  sender's self-check rejects and replaces, so they never reach a receiver.
- **Without the key, the statistics stay close to chance.** The positive-sign
  share came out slightly lower for stego photos (49.72 % against 49.96 %).
  The starting noises themselves are identically distributed: 300 draws each
  gave 50.018 % and 50.009 % positive carriers. Every photo is a deterministic
  function of its noise, so the gap is sampling variation from 30 photos per class, not a
  leak. A larger run would narrow it further.
- **Pixel-domain analyzers do not find it.** Antonio's experimental learned
  detector called all 60 photos suspicious, clean and stego alike. These 256 px
  model outputs lie outside its training data, so its verdict says nothing about
  the message. The LSB detectors (chi-square, RS, sender RS, residual, regional)
  and the Fourier checks flagged at most 4 of 30 clean photos and at most 2 of
  30 stego photos. That is no better than chance.

This is a small sample on three models. It shows that the obvious keyless
checks fail. It does not prove that no detector could succeed.

## Limits

- The PNG must arrive unchanged. Resizing, cropping, JPEG conversion or
  filters destroy the signs the decoder reads.
- Anyone with the image and the key can read the message. Without the key,
  the recovered carriers are standard Gaussian with uniformly random signs,
  the same as for a clean image. This follows from the construction, and the
  keyless checks in [Detection](#detection) stayed near chance on 60 real
  photos. It is not a proof of undetectability.
- The models know only their subject. A bedroom model makes bedrooms.
- About one draw in ten is a poor picture (abstract texture or a smeared
  room), and the bedroom and church models sometimes reproduce faint
  stock-photo watermarks from their training data. Hiding again gives a new
  picture.

## Tests

```sh
python -m pytest -q tests/test_diffusion_hd.py tests/test_diffusion_web.py
```

The tests use the closed-form predictor from the 32 x 32 tests, so they
download nothing. They cover framing, wrong keys and subjects, tampering,
the restricted unpickler, carrier statistics, decoding with 20 % of signs
flipped, PNG round trips, detection and the HTTP routes.

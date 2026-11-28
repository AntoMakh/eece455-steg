# Diffusion image inside an LSB carrier

This additional mode accepts a carrier image and a message. It calls the existing
`diffusion_channel.noise_stego.hide_message` without changing the model, noise
coding, encryption, retries or sender verification. It then takes the returned
native **32 x 32 RGB uint8 image** and stores all of its bytes in the carrier's
RGB least significant bits using the existing `image_stego.hide_lsb`.

Recovery reverses the order: extract the native image from the carrier, then
call the existing diffusion decoder with the recovery key. The original carrier
is not needed. The same model/weights used for diffusion hiding are needed for
diffusion recovery.

## Usage

Use the existing project and optional diffusion setup. From an installed checkout:

```bash
python -m diffusion_channel.lsb_pipeline hide --carrier cover.png --message "meet at noon" --output hidden.png
python -m diffusion_channel.lsb_pipeline reveal --image hidden.png --key <64-hex-key-from-hide>
```

The hide command prints a newly generated key (or accepts `--key` to reuse a
32-byte key). Keep that key for recovery. Save and transfer the output PNG
without resizing, JPEG conversion or other pixel changes.

In the website's Studio, select **Diffusion + LSB · hide generated image in a carrier**
from **Embedding method**. Upload a carrier or choose **Use sample image**, enter
your message, and click **Hide in PNG**. Download the PNG and copy the recovery
key. In **Reveal**, upload that PNG and paste the key; its format is recognized
automatically, including rectangular carriers. The first operation may take
longer while the pretrained model downloads or loads. Other methods keep their
existing behavior.

The existing commands and Python API are also available:

```python
from diffusion_channel import lsb_pipeline

result = lsb_pipeline.hide_message(carrier_rgb_uint8, message_bytes, key_bytes)
message = lsb_pipeline.reveal_message(result.image, key_bytes)
native = lsb_pipeline.extract_native(result.image)  # optional intermediate image
```

## Format and limits

- 32 x 32 is the image resolution, not a 1,024-bit bitmap. The RGB image contains
  3,072 bytes (24,576 bits). Thresholding it would destroy data required for recovery.
- The outer payload is `DLS1` followed by those bytes in row-major RGB order.
  The existing LSB framing adds `LSB1` plus a four-byte big-endian payload length.
- Total carrier requirement: 3,084 bytes of LSB capacity, or 24,672 RGB channel
  samples. A 91 x 91 RGB carrier is large enough; rectangular carriers also work.
- The message limit stays `noise_stego.MAX_MESSAGE_BYTES`; the larger carrier
  does not increase diffusion's message capacity.
- Only one least significant bit per used RGB sample changes. The carrier array
  is copied; no resizing is performed. CLI input is converted to RGB, so alpha
  channels are not carried into the output.
- Ordinary LSB payloads, unsupported markers and invalid lengths are rejected
  before diffusion runs. The existing diffusion authentication checks the key
  and decoded message. This adds no new robustness against image editing and
  makes no claim of undetectability.

## Validation

```bash
python -m pytest -q tests/test_diffusion_lsb_pipeline.py
```

Tests verify exact native-byte transport, PNG round trips through both layers,
wrong-key rejection, UTF-8 and maximum-size messages, carrier preservation,
capacity checks, malformed payloads and CLI recovery. They use the project's
analytic diffusion model, so they do not download pretrained weights.

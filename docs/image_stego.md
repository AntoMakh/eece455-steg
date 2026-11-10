# Image steganography package

This branch provides the message channel owned by Charbel. Its public functions accept an `H x W x 3` RGB `numpy.uint8` array and a `bytes` payload. They return a new RGB `uint8` array or recovered `bytes`; inputs are not modified. Export the result to **PNG** and reload it before recovery. JPEG, image resizing, filtering and color conversion after export are outside this format.

## Install and run

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
python -m image_stego.web
python benchmarks/benchmark_image_stego.py
```

Open `http://127.0.0.1:5000`. The Hide page generates a random 32-byte AES key, displays it as 64 hex characters and offers a stego PNG download. It also shows an interactive cover/stego comparison and a sample of ciphertext bits. With Fourier selected, it compares the blue-channel FFT spectra before and after embedding, highlights their difference, maps the 8 × 8 blocks carrying packet bits and amplifies the image-space pixel changes. With LSB selected, it compares the first RGB bit-plane slots before and after, marks flipped slots, and arranges affected pixels in reading order as a square grid. Spectrum previews use at most a top-left 512 × 512 crop; they are explanatory previews, not recovery inputs. The Recover page takes the key and PNG. The application keeps no image or key files on the server. It is a local demonstration, not an authenticated production service.

## Core interface

```python
from image_stego import (
    generate_key, encrypt_packet, decrypt_packet,
    hide_fourier, recover_fourier, hide_lsb, recover_lsb,
    fourier_capacity, lsb_capacity,
)

key = generate_key()                       # 32 bytes, kept outside the image
packet = encrypt_packet(b"secret", key)    # versioned, authenticated bytes
stego_rgb = hide_fourier(cover_rgb, packet) # RGB uint8 -> RGB uint8
packet_again = recover_fourier(stego_rgb)  # RGB uint8 -> bytes
message = decrypt_packet(packet_again, key)
```

`fourier_capacity(image)` and `lsb_capacity(image)` report the maximum payload **bytes**, excluding their 8-byte stego frame. Check `len(packet)` against capacity. For a 512 x 512 image, Fourier capacity is 162 packet bytes, leaving about 129 plaintext bytes after the 33-byte AES-GCM overhead. The LSB capacity is much larger. An image smaller than the required frame raises `CapacityError` on hide or `PacketError` on recovery.

Expected errors are `InvalidImageError`, `CapacityError`, `PacketError`, `ReliabilityError`, and `AuthenticationError`, all deriving from `StegoError`. A damaged ciphertext and a wrong key both raise `AuthenticationError`; AES-GCM intentionally does not distinguish those cases.

## Wire formats

- AES packet: `E455` (4 bytes), version `0x01` (1 byte), random 12-byte nonce, AES-256-GCM ciphertext and 16-byte tag. The 17-byte header is authenticated as additional data. Each encryption generates a new nonce. The AES key is **not** in the packet or image.
- Stego frame: method magic (`FFT1` or `LSB1`), 4-byte unsigned big-endian packet length, then the packet. The length is bounded against image capacity and the implementation maximum before allocation.
- Fourier: the blue channel is divided into fixed 8 x 8 blocks. Each block's FFT coefficient `(2, 1)` has its real component quantized to one of two lattices separated by 64 units; coefficient `(6, 7)` is changed to its complex conjugate so inverse FFT values remain real. Three consecutive blocks store each bit, with majority vote on extraction. The inverse is rounded to `uint8`; hide verifies a full readback before returning. Partial edge blocks are not used.
- LSB baseline: sequential RGB least significant bits store the frame. It is a comparison method, not the Fourier channel.

The Fourier scheme is designed for reliable **lossless PNG round trips**, not resistance to JPEG or active image manipulation. Capacity, distortion and recovery can vary with the cover image. The benchmark reports PSNR, time and successful recovery for deterministic random and gradient covers; run it on any new image collection before making claims about that collection.

## Team handoff

**Lea (key channel):** Receive the 32-byte `key` from `generate_key()` as bytes. Protect it with the receiver's public-key method and embed that protected key using the diffusion channel. At recovery, Lea's channel must return the exact original 32 key bytes to `decrypt_packet(packet, key)`. The key packet should be outside the Fourier/LSB frame. There is no assumed key-channel encoding or ordering yet. The combined image must be saved and reloaded, then **both** channels recovered and tested together; this branch does not claim coexistence has been verified.

**Antonio (image analysis):** `generate_sample(cover_rgb, message_bytes, method)` returns `(stego_rgb, key, packet)`. `write_sample(...)` writes a PNG, a public `image_stego.jsonl` record and a separate gitignored `image_stego.private.jsonl` containing ground truth and key. The public record uses Karen's proposed `manifest_version=1.0` field names, `embedding_family` of `fourier` or `lsb`, and records `payload_bits_net` and `payload_bits_total`. It never includes plaintext, packet or key. The caller supplies a stable source group and split; all variants of one cover should use the same values. Keep private ground truth out of a public dataset.

```bash
python -m image_stego.samples cover.png data/generated/image_stego \
  --message "example" --source-group-id cover-001 --split train --method fourier
```

The generated images are for detector experiments, not proof of invisibility. Pair each stego with its original cover in the same split, preserve PNG bytes, and run the team manifest validator when Karen's shared package is integrated.

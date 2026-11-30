"""HD diffusion noise channel: hide a message in a photorealistic 256 x 256 image.

This is the 32 x 32 noise channel's idea at a resolution where the model makes
convincing photos. It is a separate module: ``noise_stego``, ``noise_coding``
and the 32 x 32 model are untouched, so the Diffusion + LSB pipeline keeps
working exactly as before.

How a message travels:

1. It is sealed into a fixed frame (random salt, AES-CTR ciphertext, 128-bit
   truncated HMAC-SHA256 tag) with keys derived by HKDF from the 32-byte
   recovery key. The subject (bedroom, face, church) is authenticated too.
2. The same K=7 rate-1/2 convolutional code as the 32 x 32 channel protects the
   frame, and each coded bit is repeated over several noise coefficients.
3. The carriers are the low and middle frequencies of the noise's per-channel
   orthonormal DCT (``1 <= u + v < BAND``). The model reproduces those signs
   best; the DC term is left out. A key-derived permutation assigns slots and a
   key-derived keystream masks every sign. Magnitudes are fresh ``|N(0, 1)|``,
   so every carrier is still standard Gaussian. All other coefficients are
   ordinary Gaussian noise.
4. The three DC coefficients set the picture's overall colour. Drawn freely,
   they sometimes tint the whole photo green or purple, so ``starting_noise``
   pulls them towards their shared mean (deviations scaled by
   ``DC_BALANCE``). Clean images get exactly the same treatment.
5. The model runs ``STEPS`` deterministic DDIM steps and the 256 x 256 output
   is saved as-is (no resizing). The receiver inverts DDIM, weights each
   carrier by a per-frequency reliability fitted on that model, and runs
   soft-decision Viterbi. The sender reveals every image before returning it
   and retries with fresh noise if the self-check fails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import hmac
from importlib import resources
import json
import os
import time

import numpy as np
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from common.errors import AuthenticationFailure, CapacityExceeded, CorruptPacket, StegError, UnsupportedInput

from . import sampler
from .backend import GenerationBusy, model_lock as _generation_lock
from .noise_coding import conv_encode, viterbi_decode
from .noise_stego import encode_png  # noqa: F401  (re-exported for the server and CLI)

PROTOCOL = "lackrypt-noise-hd-v1"
SIZE = 256
CHANNELS = 3
STEPS = 25
BAND = 128
DC_BALANCE = 0.3
SALT_BYTES = 16
TAG_BYTES = 16
LENGTH_BYTES = 2
OVERHEAD_BYTES = SALT_BYTES + TAG_BYTES + LENGTH_BYTES
FRAME_SIZES = (64, 128, 256)   # shorter messages use a shorter frame, so more repetition
MAX_MESSAGE_BYTES = FRAME_SIZES[-1] - OVERHEAD_BYTES
KEY_BYTES = 32
MAX_ATTEMPTS = 4
SUBJECTS = ("bedroom", "face", "church")
DEFAULT_SUBJECT = "bedroom"


class HidingFailed(StegError):
    """No noise draw passed the sender's self-check within the attempt budget."""


@dataclass
class HideResult:
    image: np.ndarray        # 256 x 256 RGB uint8, exactly what the model produced
    attempts: int
    metadata: dict = field(default_factory=dict)


# ---------------------------------------------------------------- transforms

@lru_cache(maxsize=1)
def dct_matrix() -> np.ndarray:
    """Orthonormal DCT-II matrix ``C`` (``C @ C.T == I``) for 256 samples."""
    k = np.arange(SIZE)[:, None]
    n = np.arange(SIZE)[None, :]
    matrix = np.sqrt(2.0 / SIZE) * np.cos(np.pi * (2 * n + 1) * k / (2 * SIZE))
    matrix[0] /= np.sqrt(2.0)
    return matrix


def to_dct(noise: np.ndarray) -> np.ndarray:
    c = dct_matrix()
    return c @ np.asarray(noise, dtype=np.float64) @ c.T


def from_dct(coefficients: np.ndarray) -> np.ndarray:
    c = dct_matrix()
    return c.T @ np.asarray(coefficients, dtype=np.float64) @ c


@lru_cache(maxsize=1)
def carrier_positions() -> tuple[np.ndarray, np.ndarray]:
    """Flat indices of the carrier coefficients and their frequency ``u + v``."""
    u, v = np.meshgrid(np.arange(SIZE), np.arange(SIZE), indexing="ij")
    frequency = np.broadcast_to(u + v, (CHANNELS, SIZE, SIZE)).reshape(-1)
    index = np.flatnonzero((frequency >= 1) & (frequency < BAND))
    frequency = frequency[index].copy()
    index.setflags(write=False)
    frequency.setflags(write=False)
    return index, frequency


SLOTS = int(CHANNELS * (BAND * (BAND + 1) // 2 - 1))


@lru_cache(maxsize=len(SUBJECTS))
def reliability_weights(subject: str) -> np.ndarray:
    """Per-frequency LLR slopes (index ``u + v``) fitted on the subject's model."""
    text = resources.files("diffusion_channel").joinpath("resources/hd_llr_weights.json").read_text()
    weights = np.asarray(json.loads(text)[_check_subject(subject)]["weights"], dtype=np.float64)
    if weights.shape != (BAND,):
        raise ValueError(f"hd_llr_weights.json must hold {BAND} weights per subject")
    return weights


# ---------------------------------------------------------------- key material

def _check_key(key: bytes) -> bytes:
    if not isinstance(key, bytes) or len(key) != KEY_BYTES:
        raise UnsupportedInput("The recovery key must be exactly 32 bytes.")
    return key


def _check_subject(subject: str) -> str:
    if subject not in SUBJECTS:
        raise UnsupportedInput(f"Choose one of these subjects: {', '.join(SUBJECTS)}.")
    return subject


def _derive(key: bytes, info: str, salt: bytes | None = None) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=f"{PROTOCOL}/{info}".encode()).derive(key)


def _keystream(key: bytes, length: int) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CTR(bytes(16))).encryptor()
    return encryptor.update(bytes(length)) + encryptor.finalize()


@lru_cache(maxsize=16)
def _layout_cached(key: bytes) -> tuple[np.ndarray, np.ndarray]:
    stream = _keystream(_derive(key, "layout"), 8 * SLOTS + (SLOTS + 7) // 8)
    permutation = np.argsort(np.frombuffer(stream[: 8 * SLOTS], dtype=">u8"), kind="stable")
    mask = np.unpackbits(np.frombuffer(stream[8 * SLOTS:], dtype=np.uint8))[:SLOTS]
    permutation.setflags(write=False)
    mask.setflags(write=False)
    return permutation, mask


def coded_bits(frame_bytes: int) -> int:
    return 2 * (8 * frame_bytes + 6)


def frame_size_for(message_bytes: int) -> int:
    """The smallest frame that holds a message of this length."""
    for size in FRAME_SIZES:
        if message_bytes <= size - OVERHEAD_BYTES:
            return size
    raise CapacityExceeded(
        f"The HD diffusion channel holds up to {MAX_MESSAGE_BYTES} message bytes; this message has {message_bytes}."
    )


def layout(key: bytes, frame_bytes: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (slot -> carrier permutation, sign mask, slot -> coded-bit owner)."""
    permutation, mask = _layout_cached(_check_key(key))
    return permutation, mask, np.arange(SLOTS) % coded_bits(frame_bytes)


# ---------------------------------------------------------------- framing

def _mac(key: bytes, salt: bytes, subject: str, encrypted: bytes) -> bytes:
    data = PROTOCOL.encode() + b"/" + subject.encode() + len(encrypted).to_bytes(2, "big") + salt + encrypted
    return hmac.new(_derive(key, "mac", salt), data, hashlib.sha256).digest()[:TAG_BYTES]


def seal(message: bytes, key: bytes, subject: str = DEFAULT_SUBJECT, salt: bytes | None = None) -> bytes:
    """Encrypt and authenticate ``message`` into the smallest frame in ``FRAME_SIZES`` that fits."""
    _check_key(key)
    _check_subject(subject)
    if not isinstance(message, bytes):
        raise UnsupportedInput("The message must be bytes.")
    body_bytes = frame_size_for(len(message)) - SALT_BYTES - TAG_BYTES
    salt = os.urandom(SALT_BYTES) if salt is None else salt
    if len(salt) != SALT_BYTES:
        raise ValueError(f"salt must be {SALT_BYTES} bytes")
    body = len(message).to_bytes(LENGTH_BYTES, "big") + message
    body += bytes(body_bytes - len(body))
    encrypted = _xor(body, _keystream(_derive(key, "encrypt", salt), body_bytes))
    return salt + encrypted + _mac(key, salt, subject, encrypted)


def open_frame(frame: bytes, key: bytes, subject: str = DEFAULT_SUBJECT) -> bytes:
    """Verify and decrypt a frame. Raises AuthenticationFailure on any mismatch."""
    _check_key(key)
    _check_subject(subject)
    if not isinstance(frame, bytes) or len(frame) not in FRAME_SIZES:
        raise CorruptPacket("The HD diffusion frame has the wrong length.")
    salt, encrypted, tag = frame[:SALT_BYTES], frame[SALT_BYTES:-TAG_BYTES], frame[-TAG_BYTES:]
    if not hmac.compare_digest(tag, _mac(key, salt, subject, encrypted)):
        raise AuthenticationFailure(
            "No message for this key: wrong key, wrong subject, a different image, or changed pixels."
        )
    body = _xor(encrypted, _keystream(_derive(key, "encrypt", salt), len(encrypted)))
    size = int.from_bytes(body[:LENGTH_BYTES], "big")
    if size > MAX_MESSAGE_BYTES or any(body[LENGTH_BYTES + size:]):
        raise CorruptPacket("The authenticated HD frame has invalid padding.")
    return body[LENGTH_BYTES:LENGTH_BYTES + size]


def _xor(a: bytes, b: bytes) -> bytes:
    return (np.frombuffer(a, np.uint8) ^ np.frombuffer(b, np.uint8)).tobytes()


# ---------------------------------------------------------------- noise mapping

def _rng(rng: np.random.Generator | None) -> np.random.Generator:
    return rng or np.random.default_rng(int.from_bytes(os.urandom(32), "big"))


def starting_noise(rng: np.random.Generator | None = None, carriers: np.ndarray | None = None) -> np.ndarray:
    """(3, 256, 256) Gaussian starting noise with colour-balanced DC terms.

    ``carriers``, if given, replaces the carrier coefficients (in carrier order).
    """
    rng = _rng(rng)
    coefficients = rng.standard_normal((CHANNELS, SIZE, SIZE))
    dc = coefficients[:, 0, 0]
    coefficients[:, 0, 0] = dc.mean() + DC_BALANCE * (dc - dc.mean())
    if carriers is not None:
        coefficients.reshape(-1)[carrier_positions()[0]] = carriers
    return from_dct(coefficients)


def frame_to_noise(frame: bytes, key: bytes, rng: np.random.Generator | None = None) -> np.ndarray:
    """Starting noise whose carrier signs hold ``frame``; still standard Gaussian there."""
    if len(frame) not in FRAME_SIZES:
        raise ValueError(f"frame must be one of {FRAME_SIZES} bytes")
    rng = _rng(rng)
    permutation, mask, owner = layout(key, len(frame))
    coded = conv_encode(np.unpackbits(np.frombuffer(frame, dtype=np.uint8)))
    signs = np.where((coded[owner] ^ mask) == 1, 1.0, -1.0)
    carriers = np.empty(SLOTS)
    carriers[permutation] = signs * np.abs(rng.standard_normal(SLOTS))
    return starting_noise(rng, carriers)


def noise_to_frame(noise: np.ndarray, key: bytes, subject: str = DEFAULT_SUBJECT,
                   frame_bytes: int = FRAME_SIZES[-1]) -> tuple[bytes, dict]:
    """Soft-decode an estimated starting noise into a candidate frame plus diagnostics."""
    permutation, mask, owner = layout(key, frame_bytes)
    index, frequency = carrier_positions()
    carriers = to_dct(noise).reshape(-1)[index]
    # Weights were fitted on carriers standardized per image, so scale does not matter.
    observed = carriers[permutation] / (carriers.std() or 1.0)
    slot_llr = reliability_weights(subject)[frequency[permutation]] * observed * (1.0 - 2.0 * mask)
    coded_llr = np.bincount(owner, weights=slot_llr, minlength=coded_bits(frame_bytes))
    frame_bits = viterbi_decode(coded_llr)
    agreement = float(np.mean((coded_llr > 0) == (conv_encode(frame_bits) == 1)))
    return np.packbits(frame_bits).tobytes(), {"frame_bytes": frame_bytes, "coded_bit_agreement": round(agreement, 4)}


def open_noise(noise: np.ndarray, key: bytes, subject: str = DEFAULT_SUBJECT) -> tuple[bytes, dict]:
    """Try every frame size on one noise estimate; the authentication tag picks the right one."""
    failure = None
    for frame_bytes in FRAME_SIZES:
        frame, diagnostics = noise_to_frame(noise, key, subject, frame_bytes)
        try:
            return open_frame(frame, key, subject), diagnostics
        except (AuthenticationFailure, CorruptPacket) as error:
            failure = error
    raise failure


# ---------------------------------------------------------------- model access

def _pretrained_model(subject: str) -> sampler.DiffusionModel:
    from .hd_backend import load_model
    return load_model(subject)


class _ModelSession:
    """Serialize CPU model use with every other diffusion request."""

    def __init__(self, model, subject: str):
        self.model, self.subject = model, subject

    def __enter__(self):
        if not _generation_lock.acquire(blocking=False):
            raise GenerationBusy("The diffusion model is busy with another request. Try again when it finishes.")
        try:
            return self.model or _pretrained_model(self.subject)
        except BaseException:
            _generation_lock.release()
            raise

    def __exit__(self, *exc):
        _generation_lock.release()


def check_image(image: np.ndarray) -> np.ndarray:
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.shape != (SIZE, SIZE, 3):
        raise UnsupportedInput(
            "HD diffusion images are 256 x 256 RGB PNGs. Use the PNG exactly as it was downloaded."
        )
    return image


# ---------------------------------------------------------------- core operations

def _decode(model, image: np.ndarray, key: bytes, subject: str) -> tuple[bytes, dict]:
    return open_noise(sampler.invert(model, image, STEPS), key, subject)


def hide_message(message: bytes, key: bytes, subject: str = DEFAULT_SUBJECT, *, model=None,
                 max_attempts: int = MAX_ATTEMPTS, rng: np.random.Generator | None = None) -> HideResult:
    """Generate a 256 x 256 photo whose starting noise carries ``message``."""
    started = time.perf_counter()
    frame = seal(message, key, subject)  # validates key, subject and capacity before model work
    with _ModelSession(model, subject) as active:
        for attempt in range(1, max_attempts + 1):
            image = sampler.generate(active, frame_to_noise(frame, key, rng), STEPS)
            try:
                recovered, diagnostics = _decode(active, image, key, subject)
            except (AuthenticationFailure, CorruptPacket):
                continue
            if recovered == message:
                return HideResult(image, attempt, {
                    "method": "diffusion-noise-hd",
                    "protocol": PROTOCOL,
                    "subject": subject,
                    "steps": STEPS,
                    "attempts": attempt,
                    "message_bytes": len(message),
                    "frame_bytes": len(frame),
                    "capacity_bytes": MAX_MESSAGE_BYTES,
                    "output_size": [SIZE, SIZE],
                    "self_check": diagnostics,
                    "duration_seconds": round(time.perf_counter() - started, 3),
                })
    raise HidingFailed(f"The message could not be verified after {max_attempts} noise draws. Try again.")


def reveal_message(image: np.ndarray, key: bytes, subject: str = DEFAULT_SUBJECT, *, model=None) -> bytes:
    """Recover the message hidden by ``hide_message``. Raises AuthenticationFailure otherwise."""
    check_image(image)
    _check_key(key)
    _check_subject(subject)
    with _ModelSession(model, subject) as active:
        return _decode(active, image, key, subject)[0]


def generate_clean(subject: str = DEFAULT_SUBJECT, *, model=None,
                   rng: np.random.Generator | None = None) -> np.ndarray:
    """Same pipeline as ``hide_message`` from plain (colour-balanced) noise, with no message."""
    _check_subject(subject)
    with _ModelSession(model, subject) as active:
        return sampler.generate(active, starting_noise(rng), STEPS)


def detect(image: np.ndarray, key: bytes | None = None, subject: str = DEFAULT_SUBJECT, *, model=None) -> dict:
    """Invert an image; report keyless noise statistics and, with a key, a definite answer."""
    check_image(image)
    _check_subject(subject)
    if key is not None:
        _check_key(key)
    with _ModelSession(model, subject) as active:
        noise = sampler.invert(active, image, STEPS)
    keyed = None
    if key is not None:
        try:
            keyed = {"message_found": True, **open_noise(noise, key, subject)[1]}
        except (AuthenticationFailure, CorruptPacket):
            keyed = {"message_found": False}
    statistics = _hd_statistics(noise)
    return {
        "method": "diffusion-noise-hd",
        "subject": subject,
        "steps": STEPS,
        "keyless": statistics,
        "keyed": keyed,
        "summary": _summarize(keyed),
    }


def _hd_statistics(noise: np.ndarray) -> dict:
    index, _ = carrier_positions()
    carriers = to_dct(noise).reshape(-1)[index]
    standardized = (noise - noise.mean()) / (noise.std() or 1.0)
    horizontal = float(np.mean(standardized[:, :, 1:] * standardized[:, :, :-1]))
    vertical = float(np.mean(standardized[:, 1:, :] * standardized[:, :-1, :]))
    centred = carriers - carriers.mean()
    kurtosis = float(np.mean(centred ** 4) / (np.mean(centred ** 2) ** 2 or 1.0))
    return {
        "noise_std": round(float(noise.std()), 4),
        "carrier_positive_fraction": round(float(np.mean(carriers > 0)), 4),
        "carrier_kurtosis": round(kurtosis, 4),
        "neighbor_correlation": round((horizontal + vertical) / 2, 4),
    }


def _summarize(keyed: dict | None) -> str:
    if keyed is not None:
        return (
            "The key opens an authenticated hidden message."
            if keyed["message_found"]
            else "This key does not open a hidden message for this subject's model."
        )
    return (
        "Without the key, the recovered noise cannot show whether a message is present: the carriers keep "
        "standard Gaussian statistics, and clean images go through the same pipeline. Provide the recovery "
        "key (and the subject used) for a definite answer."
    )


# ---------------------------------------------------------------- command line

def format_key(subject: str, key: bytes) -> str:
    """The shareable recovery key: the subject's name, then the 32-byte key in hex."""
    return f"hd-{_check_subject(subject)}:{_check_key(key).hex()}"


def parse_key(text: str) -> tuple[str, bytes]:
    prefix, _, hexadecimal = text.strip().partition(":")
    subject = prefix.removeprefix("hd-")
    try:
        key = bytes.fromhex(hexadecimal)
    except ValueError:
        key = b""
    if not prefix.startswith("hd-") or subject not in SUBJECTS or len(key) != KEY_BYTES:
        raise UnsupportedInput("HD recovery keys look like hd-bedroom: followed by 64 hexadecimal characters.")
    return subject, key


def main(argv=None):
    import argparse
    from pathlib import Path

    from PIL import Image

    from .__main__ import write_atomically
    from .backend import GenerationUnavailable

    parser = argparse.ArgumentParser(description="Hide a message in a photorealistic 256 x 256 diffusion image.")
    commands = parser.add_subparsers(dest="command", required=True)
    hide = commands.add_parser("hide")
    hide.add_argument("--message", required=True)
    hide.add_argument("--subject", choices=SUBJECTS, default=DEFAULT_SUBJECT)
    hide.add_argument("--output", type=Path, required=True)
    reveal = commands.add_parser("reveal")
    reveal.add_argument("--image", type=Path, required=True)
    reveal.add_argument("--key", required=True, help="hd-<subject>:<64 hex>, as printed by hide")
    args = parser.parse_args(argv)
    if args.command == "hide" and args.output.suffix.lower() != ".png":
        parser.error("Choose a .png output file.")
    try:
        if args.command == "hide":
            key = os.urandom(KEY_BYTES)
            result = hide_message(args.message.encode("utf-8"), key, args.subject)
            write_atomically(args.output, encode_png(result.image))
            print(json.dumps({"output": str(args.output), "key": format_key(args.subject, key), **result.metadata}))
        else:
            subject, key = parse_key(args.key)
            with Image.open(args.image) as source:
                image = np.asarray(source.convert("RGB"), dtype=np.uint8)
            message = reveal_message(image, key, subject)
            print(json.dumps({"message": message.decode("utf-8", errors="replace"), "subject": subject}))
    except (StegError, GenerationBusy, GenerationUnavailable, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

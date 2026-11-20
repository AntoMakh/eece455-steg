"""Message coding for the diffusion noise channel.

Pure NumPy and ``cryptography``; no model or PyTorch import happens here.

The hidden message lives in the *signs* of the diffusion model's starting
noise. The noise is still exactly standard Gaussian:

1. The message is sealed into a fixed 40-byte frame (random salt, AES-CTR
   ciphertext, truncated HMAC-SHA256 tag). Keys are derived with HKDF from the
   32-byte recovery key, so the frame bytes look uniformly random.
2. A rate-1/2 convolutional code (K=7, generators 171/133 octal) protects the
   frame. Each coded bit is repeated across about five noise coefficients.
3. A key-derived permutation chooses which orthonormal-DCT coefficient of the
   noise carries each repetition, and a key-derived keystream masks every sign.
4. Each coefficient is ``sign * |z|`` with fresh ``z ~ N(0, 1)``. Because the
   masked signs are uniform and independent of the magnitudes, and the DCT is
   orthonormal, the resulting noise image is i.i.d. N(0, 1).

The receiver estimates the starting noise by DDIM inversion, converts it back
to DCT coefficients, weights each one by a per-frequency reliability, and
decodes with soft-decision Viterbi.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import hmac
import json
from importlib import resources
import os

import numpy as np
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from common.errors import AuthenticationFailure, CapacityExceeded, CorruptPacket, UnsupportedInput

PROTOCOL = "lackrypt-noise-v1"
SIZE = 32
CHANNELS = 3
SLOTS = CHANNELS * SIZE * SIZE
SALT_BYTES = 8
TAG_BYTES = 8
FRAME_BYTES = 40
BODY_BYTES = FRAME_BYTES - SALT_BYTES - TAG_BYTES
MAX_MESSAGE_BYTES = BODY_BYTES - 1
KEY_BYTES = 32

_CONSTRAINT = 7
_GENERATORS = (0o171, 0o133)
_STATES = 1 << (_CONSTRAINT - 1)
CODED_BITS = 2 * (8 * FRAME_BYTES + _CONSTRAINT - 1)


# ---------------------------------------------------------------- transforms

@lru_cache(maxsize=1)
def dct_matrix() -> np.ndarray:
    """Orthonormal DCT-II matrix ``C`` so that ``C @ C.T == I``."""
    k = np.arange(SIZE)[:, None]
    n = np.arange(SIZE)[None, :]
    matrix = np.sqrt(2.0 / SIZE) * np.cos(np.pi * (2 * n + 1) * k / (2 * SIZE))
    matrix[0] /= np.sqrt(2.0)
    return matrix


def to_dct(noise: np.ndarray) -> np.ndarray:
    """Per-channel 2-D orthonormal DCT of a (3, 32, 32) array."""
    c = dct_matrix()
    return np.einsum("ij,cjk,lk->cil", c, noise, c)


def from_dct(coefficients: np.ndarray) -> np.ndarray:
    c = dct_matrix()
    return np.einsum("ji,cjk,kl->cil", c, coefficients, c)


@lru_cache(maxsize=1)
def coefficient_frequency() -> np.ndarray:
    """Frequency index ``u + v`` (0..62) of each flattened DCT coefficient."""
    u, v = np.meshgrid(np.arange(SIZE), np.arange(SIZE), indexing="ij")
    return np.broadcast_to(u + v, (CHANNELS, SIZE, SIZE)).reshape(-1).copy()


@lru_cache(maxsize=1)
def reliability_weights() -> np.ndarray:
    """Per-frequency LLR slope fitted on the pinned CIFAR-10 checkpoint."""
    text = resources.files("diffusion_channel").joinpath("resources/llr_weights.json").read_text()
    weights = np.asarray(json.loads(text)["weights"], dtype=np.float64)
    if weights.shape != (2 * SIZE - 1,):
        raise ValueError("llr_weights.json must hold 63 weights")
    return weights


# ---------------------------------------------------------------- key material

def _check_key(key: bytes) -> bytes:
    if not isinstance(key, bytes) or len(key) != KEY_BYTES:
        raise UnsupportedInput("The recovery key must be exactly 32 bytes.")
    return key


def _derive(key: bytes, info: str, salt: bytes | None = None, length: int = 32) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(), length=length, salt=salt, info=f"{PROTOCOL}/{info}".encode()
    ).derive(key)


def _keystream(key: bytes, length: int) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CTR(bytes(16))).encryptor()
    return encryptor.update(bytes(length)) + encryptor.finalize()


@lru_cache(maxsize=64)
def _layout_cached(key: bytes) -> tuple[np.ndarray, np.ndarray]:
    stream = _keystream(_derive(key, "layout"), 8 * SLOTS + SLOTS // 8)
    order = np.frombuffer(stream[: 8 * SLOTS], dtype=">u8")
    permutation = np.argsort(order, kind="stable")
    mask = np.unpackbits(np.frombuffer(stream[8 * SLOTS:], dtype=np.uint8))
    permutation.setflags(write=False)
    mask.setflags(write=False)
    return permutation, mask


def layout(key: bytes) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (slot -> coefficient permutation, sign mask, slot -> coded-bit owner)."""
    permutation, mask = _layout_cached(_check_key(key))
    owner = np.arange(SLOTS) % CODED_BITS
    return permutation, mask, owner


# ---------------------------------------------------------------- framing

def seal(message: bytes, key: bytes, salt: bytes | None = None) -> bytes:
    """Encrypt and authenticate ``message`` into a fixed 40-byte frame."""
    _check_key(key)
    if not isinstance(message, bytes):
        raise UnsupportedInput("The message must be bytes.")
    if len(message) > MAX_MESSAGE_BYTES:
        raise CapacityExceeded(
            f"The diffusion noise channel holds up to {MAX_MESSAGE_BYTES} message bytes; "
            f"this message has {len(message)}."
        )
    salt = os.urandom(SALT_BYTES) if salt is None else salt
    if len(salt) != SALT_BYTES:
        raise ValueError("salt must be 8 bytes")
    body = bytes([len(message)]) + message + bytes(BODY_BYTES - 1 - len(message))
    encrypted = _xor(body, _keystream(_derive(key, "encrypt", salt), BODY_BYTES))
    tag = hmac.new(_derive(key, "mac", salt), PROTOCOL.encode() + salt + encrypted, hashlib.sha256).digest()
    return salt + encrypted + tag[:TAG_BYTES]


def open_frame(frame: bytes, key: bytes) -> bytes:
    """Verify and decrypt a frame. Raises AuthenticationFailure on any mismatch."""
    _check_key(key)
    if not isinstance(frame, bytes) or len(frame) != FRAME_BYTES:
        raise CorruptPacket("The diffusion frame has the wrong length.")
    salt, encrypted, tag = frame[:SALT_BYTES], frame[SALT_BYTES:-TAG_BYTES], frame[-TAG_BYTES:]
    expected = hmac.new(_derive(key, "mac", salt), PROTOCOL.encode() + salt + encrypted, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected[:TAG_BYTES]):
        raise AuthenticationFailure("No message for this key: wrong key, a different image, or damaged pixels.")
    body = _xor(encrypted, _keystream(_derive(key, "encrypt", salt), BODY_BYTES))
    size = body[0]
    if size > MAX_MESSAGE_BYTES or any(body[1 + size:]):
        raise CorruptPacket("The authenticated diffusion frame has invalid padding.")
    return body[1:1 + size]


def _xor(a: bytes, b: bytes) -> bytes:
    return (np.frombuffer(a, np.uint8) ^ np.frombuffer(b, np.uint8)).tobytes()


# ---------------------------------------------------------------- convolutional code

@lru_cache(maxsize=1)
def _trellis() -> tuple[np.ndarray, np.ndarray]:
    next_state = np.zeros((_STATES, 2), dtype=np.int64)
    output = np.zeros((_STATES, 2, 2), dtype=np.int64)
    for state in range(_STATES):
        for bit in range(2):
            register = (bit << (_CONSTRAINT - 1)) | state
            output[state, bit] = [bin(register & g).count("1") & 1 for g in _GENERATORS]
            next_state[state, bit] = register >> 1
    return next_state, output


def conv_encode(bits: np.ndarray) -> np.ndarray:
    next_state, output = _trellis()
    state, coded = 0, []
    for bit in list(np.asarray(bits, dtype=np.int64)) + [0] * (_CONSTRAINT - 1):
        coded.extend(output[state, bit])
        state = next_state[state, bit]
    return np.asarray(coded, dtype=np.uint8)


def viterbi_decode(llr: np.ndarray) -> np.ndarray:
    """Soft Viterbi. ``llr[i] = log P(coded_i = 1) / P(coded_i = 0)``."""
    next_state, output = _trellis()
    steps = len(llr) // 2
    signs = 2.0 * output - 1.0
    from_state = np.repeat(np.arange(_STATES), 2)
    from_bit = np.tile([0, 1], _STATES)
    to_state = next_state[from_state, from_bit]
    metric = np.full(_STATES, -np.inf)
    metric[0] = 0.0
    back_state = np.zeros((steps, _STATES), dtype=np.int64)
    back_bit = np.zeros((steps, _STATES), dtype=np.int64)
    for step in range(steps):
        branch = metric[:, None] + 0.5 * (signs @ llr[2 * step:2 * step + 2])
        candidates = branch.reshape(-1)
        order = np.argsort(candidates, kind="stable")
        updated = np.full(_STATES, -np.inf)
        updated[to_state[order]] = candidates[order]
        back_state[step, to_state[order]] = from_state[order]
        back_bit[step, to_state[order]] = from_bit[order]
        metric = updated
    state, decoded = 0, np.zeros(steps, dtype=np.uint8)
    for step in range(steps - 1, -1, -1):
        decoded[step] = back_bit[step, state]
        state = back_state[step, state]
    return decoded[: steps - (_CONSTRAINT - 1)]


# ---------------------------------------------------------------- noise mapping

def frame_to_noise(frame: bytes, key: bytes, rng: np.random.Generator | None = None) -> np.ndarray:
    """Build (3, 32, 32) standard-Gaussian starting noise whose signs carry ``frame``."""
    if len(frame) != FRAME_BYTES:
        raise ValueError("frame must be 40 bytes")
    rng = rng or np.random.default_rng(int.from_bytes(os.urandom(32), "big"))
    permutation, mask, owner = layout(key)
    coded = conv_encode(np.unpackbits(np.frombuffer(frame, dtype=np.uint8)))
    slot_bits = coded[owner] ^ mask
    coefficients = np.empty(SLOTS)
    coefficients[permutation] = np.where(slot_bits == 1, 1.0, -1.0) * np.abs(rng.standard_normal(SLOTS))
    return from_dct(coefficients.reshape(CHANNELS, SIZE, SIZE))


def noise_to_frame(noise: np.ndarray, key: bytes) -> tuple[bytes, dict]:
    """Soft-decode an estimated starting noise into a candidate frame plus diagnostics."""
    permutation, mask, owner = layout(key)
    coefficients = to_dct(np.asarray(noise, dtype=np.float64)).reshape(-1)
    # Weights were fitted on standardized inverted noise, so scale does not matter.
    observed = coefficients[permutation] / (coefficients.std() or 1.0)
    slot_llr = reliability_weights()[coefficient_frequency()[permutation]] * observed
    slot_llr = slot_llr * (1.0 - 2.0 * mask)
    coded_llr = np.bincount(owner, weights=slot_llr, minlength=CODED_BITS)
    frame_bits = viterbi_decode(coded_llr)
    recoded = conv_encode(frame_bits)
    agreement = float(np.mean((coded_llr > 0) == (recoded == 1)))
    return np.packbits(frame_bits).tobytes(), {"coded_bit_agreement": round(agreement, 4)}

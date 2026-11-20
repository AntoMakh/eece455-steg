"""Layered mode: diffusion noise carries a session key, Fourier carries the message.

This is separate from the plain noise channel in ``noise_stego``, which holds the
message itself. Here:

1. A fresh 16-byte session secret goes into the diffusion starting noise,
   locked with the recovery key, as ``MARKER + session``.
2. The message is encrypted with AES-256-GCM under a key derived from the
   session secret and embedded with Charbel's Fourier method
   (``image_stego.hide_fourier``) into that same generated image.

The receiver needs only the recovery key: inversion yields the session
secret, which opens the Fourier packet. A 512-pixel image holds far more
message bytes this way than the noise channel alone. Fourier changes one
non-DC frequency in each 8 x 8 blue-channel block, so the 16 x 16 block means
that the diffusion receiver reads are almost unchanged. The sender verifies
both layers before returning an image.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import time

import numpy as np
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from common.errors import AuthenticationFailure, CorruptPacket, StegError
from image_stego import decrypt_packet, encrypt_packet, fourier_capacity, hide_fourier, recover_fourier
from image_stego.crypto import MIN_PACKET_SIZE
from image_stego.errors import StegoError

from . import noise_stego

MARKER = b"\x1bLF1"
SESSION_BYTES = 16
MAX_ATTEMPTS = 3
MAX_MESSAGE_BYTES = fourier_capacity(np.zeros((noise_stego.EXPORT_SIZE,) * 2 + (3,), np.uint8)) - MIN_PACKET_SIZE


class LayeredHidingFailed(StegError):
    """The two layers could not both be verified within the attempt budget."""


@dataclass
class LayeredResult:
    image: np.ndarray
    metadata: dict = field(default_factory=dict)


def _message_key(session: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b"lackrypt-layered-v1/fourier-message").derive(session)


def hide_layered(message: bytes, key: bytes, *, model=None, max_attempts: int = MAX_ATTEMPTS,
                 rng: np.random.Generator | None = None) -> LayeredResult:
    if not isinstance(message, bytes) or not message:
        raise ValueError("Enter a message to hide.")
    if len(message) > MAX_MESSAGE_BYTES:
        raise ValueError(f"Layered mode holds up to {MAX_MESSAGE_BYTES} message bytes; this message has {len(message)}.")
    started = time.perf_counter()
    for attempt in range(1, max_attempts + 1):
        session = os.urandom(SESSION_BYTES)
        carrier = noise_stego.hide_message(MARKER + session, key, model=model, rng=rng)
        packet = encrypt_packet(message, _message_key(session))
        try:
            stego = hide_fourier(carrier.image, packet)
            if noise_stego.reveal_message(stego, key, model=model) != MARKER + session:
                continue
        except (StegoError, AuthenticationFailure, CorruptPacket):
            continue
        changed = int(np.count_nonzero(np.any(stego != carrier.image, axis=2)))
        return LayeredResult(stego, {
            "method": "diffusion-noise+fourier",
            "attempts": attempt,
            "noise_layer": {**carrier.metadata, "payload": "session key"},
            "fourier_layer": {
                "packet_bytes": len(packet),
                "message_bytes": len(message),
                "capacity_bytes": MAX_MESSAGE_BYTES,
                "changed_pixels": changed,
            },
            "duration_seconds": round(time.perf_counter() - started, 3),
        })
    raise LayeredHidingFailed(f"Both layers could not be verified after {max_attempts} attempts. Try again.")


def open_image(image: np.ndarray, key: bytes, *, model=None) -> tuple[str, bytes]:
    """Reveal either a plain noise-channel message or a layered message.

    Returns ("diffusion", message) or ("diffusion+fourier", message).
    """
    payload = noise_stego.reveal_message(image, key, model=model)
    if not (payload.startswith(MARKER) and len(payload) == len(MARKER) + SESSION_BYTES):
        return "diffusion", payload
    packet = recover_fourier(image)
    return "diffusion+fourier", decrypt_packet(packet, _message_key(payload[len(MARKER):]))


def reveal_layered(image: np.ndarray, key: bytes, *, model=None) -> bytes:
    method, message = open_image(image, key, model=model)
    if method != "diffusion+fourier":
        raise CorruptPacket("This image holds a plain diffusion message, not a layered one.")
    return message

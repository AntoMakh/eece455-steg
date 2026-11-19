"""Shared contracts for the EECE 455 platform.

Ownership (proposal 5.2): Charbel leads packet/crypto design, Karen leads
manifest design. Changes here need review from every affected owner.
"""

from .errors import (
    StegError,
    UnsupportedInput,
    CapacityExceeded,
    ExtractionFailure,
    CorruptPacket,
    AuthenticationFailure,
)
from .results import DetectionResult, Evidence

__all__ = [
    "StegError",
    "UnsupportedInput",
    "CapacityExceeded",
    "ExtractionFailure",
    "CorruptPacket",
    "AuthenticationFailure",
    "DetectionResult",
    "Evidence",
]

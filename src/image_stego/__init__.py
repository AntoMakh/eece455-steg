"""RGB uint8 image and bytes-based steganography interfaces."""

from .crypto import decrypt_packet, encrypt_packet, generate_key
from .errors import AuthenticationError, CapacityError, InvalidImageError, PacketError, ReliabilityError, StegoError
from .fourier import fourier_capacity, hide_fourier, recover_fourier
from .lsb import hide_lsb, lsb_capacity, recover_lsb

__all__ = [
    "AuthenticationError", "CapacityError", "InvalidImageError", "PacketError", "ReliabilityError", "StegoError",
    "generate_key", "encrypt_packet", "decrypt_packet", "hide_lsb", "recover_lsb",
    "lsb_capacity", "hide_fourier", "recover_fourier", "fourier_capacity",
]

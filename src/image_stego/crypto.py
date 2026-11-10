"""Versioned AES-256-GCM packet. Keys are external to the stego image."""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .errors import AuthenticationError, PacketError

MAGIC = b"E455"
VERSION = 1
NONCE_SIZE = 12
TAG_SIZE = 16
HEADER_SIZE = 4 + 1 + NONCE_SIZE
MIN_PACKET_SIZE = HEADER_SIZE + TAG_SIZE
MAX_PACKET_SIZE = 1_000_000


def generate_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def _key(key: bytes) -> bytes:
    if not isinstance(key, bytes) or len(key) != 32:
        raise PacketError("AES-256 key must be exactly 32 bytes")
    return key


def encrypt_packet(plaintext: bytes, key: bytes) -> bytes:
    if not isinstance(plaintext, bytes):
        raise PacketError("plaintext must be bytes")
    _key(key)
    nonce = os.urandom(NONCE_SIZE)
    header = MAGIC + bytes([VERSION]) + nonce
    packet = header + AESGCM(key).encrypt(nonce, plaintext, header)
    if len(packet) > MAX_PACKET_SIZE:
        raise PacketError("packet exceeds the supported size")
    return packet


def decrypt_packet(packet: bytes, key: bytes) -> bytes:
    _key(key)
    if not isinstance(packet, bytes) or len(packet) < MIN_PACKET_SIZE or len(packet) > MAX_PACKET_SIZE:
        raise PacketError("packet length is invalid")
    if packet[:4] != MAGIC or packet[4] != VERSION:
        raise PacketError("packet magic or version is unsupported")
    header = packet[:HEADER_SIZE]
    try:
        return AESGCM(key).decrypt(header[5:], packet[HEADER_SIZE:], header)
    except InvalidTag as exc:
        raise AuthenticationError("wrong key or damaged encrypted packet") from exc

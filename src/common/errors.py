"""Typed failures shared by every subsystem (proposal 5.1 failure contract).

Never return plausible-looking partial output as a success: raise one of these.
"""


class StegError(Exception):
    """Base class for platform failures."""


class UnsupportedInput(StegError):
    """Input type, encoding, or format is outside what the module supports."""


class CapacityExceeded(StegError):
    """The carrier cannot hold the requested payload under the given config."""


class ExtractionFailure(StegError):
    """No well-formed embedded data could be located/extracted."""


class CorruptPacket(StegError):
    """Data was located but framing/length/checksum is inconsistent."""


class AuthenticationFailure(StegError):
    """Authenticated decryption failed (wrong key or tampered packet)."""

class StegoError(Exception):
    """Base class for expected input and recovery failures."""


class InvalidImageError(StegoError, ValueError):
    """The carrier is not an H x W x 3 RGB uint8 array."""


class CapacityError(StegoError, ValueError):
    """The carrier cannot hold the complete framed payload."""


class PacketError(StegoError, ValueError):
    """A packet or steganography frame is missing, truncated or unsupported."""


class AuthenticationError(StegoError, ValueError):
    """The key is wrong or the authenticated packet was modified."""


class ReliabilityError(StegoError, ValueError):
    """The embedded data did not survive the image's uint8 conversion."""

"""Known-rule text encoders used as *controlled data generators*.

Each encoder can embed bits into a cover text and extract them again when the
rule is known. Extraction is a separate operation from detection: the
detectors in `char_detector` / `linguistic` never call `decode`.

Framing
-------
"compact": [length: 8 bits][payload][CRC-8], payload 1..255 bytes. A cover
           usually fails extraction (no symbols, length 0, CRC mismatch), but a
           random 1/256 CRC collision is possible on natural text.
"raw":     bits only; the receiver must know `n_bits` in advance. Used for
           low-capacity channels (synonyms) where 16 framing bits are costly.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Callable, Sequence

from common.errors import CapacityExceeded, CorruptPacket, ExtractionFailure, UnsupportedInput

from .unicode_tables import LATIN_TO_CYRILLIC

# ----------------------------------------------------------------- framing
def bytes_to_bits(data: bytes) -> list[int]:
    return [(b >> (7 - i)) & 1 for b in data for i in range(8)]


def bits_to_bytes(bits: Sequence[int]) -> bytes:
    if len(bits) % 8:
        raise ValueError("bit count is not a multiple of 8")
    out = bytearray()
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i : i + 8]:
            v = (v << 1) | (b & 1)
        out.append(v)
    return bytes(out)


def crc8(data: bytes, poly: int = 0x07, init: int = 0x00) -> int:
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def frame_compact(payload: bytes) -> list[int]:
    if not 1 <= len(payload) <= 255:
        raise CapacityExceeded(f"compact framing supports 1..255 bytes, got {len(payload)}")
    return bytes_to_bits(bytes([len(payload)]) + payload + bytes([crc8(payload)]))


def unframe_compact(bits: Sequence[int]) -> bytes:
    if len(bits) < 24:
        raise ExtractionFailure(f"only {len(bits)} bits available; a compact frame needs >= 24")
    n = bits_to_bytes(list(bits[:8]))[0]
    if n == 0:
        raise ExtractionFailure("length field is zero: no embedded frame")
    need = 8 + 8 * n + 8
    if len(bits) < need:
        raise CorruptPacket(f"length field says {n} bytes but only {len(bits)} bits are available")
    payload = bits_to_bytes(list(bits[8 : 8 + 8 * n]))
    crc = bits_to_bytes(list(bits[8 + 8 * n : need]))[0]
    if crc != crc8(payload):
        raise CorruptPacket("CRC-8 mismatch: data located but not a valid frame")
    return payload


@dataclass
class EncodeResult:
    text: str
    family: str
    encoder_version: str
    framing: str
    payload_bits_net: int
    payload_bits_total: int
    carrier_units: int  # available bit slots in the cover
    changed_units: int  # code points / words actually changed or inserted
    config: dict[str, Any] = field(default_factory=dict)


class TextEncoder(ABC):
    family: str = ""
    version: str = "0.1.0"
    channel: str = "character"  # "character" | "linguistic"
    default_framing: str = "compact"

    # -- rule-specific --------------------------------------------------
    @abstractmethod
    def capacity_bits(self, cover: str) -> int: ...

    @abstractmethod
    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        """Return (stego_text, changed_units)."""

    @abstractmethod
    def read_bits(self, text: str) -> list[int]:
        """All bits readable under this rule, in order."""

    def check_cover(self, cover: str) -> None:
        """Raise UnsupportedInput if the cover would make extraction ambiguous."""

    def config(self) -> dict[str, Any]:
        return {}

    # -- generic ----------------------------------------------------------
    def encode(self, cover: str, payload: bytes, framing: str | None = None) -> EncodeResult:
        framing = framing or self.default_framing
        self.check_cover(cover)
        bits = frame_compact(payload) if framing == "compact" else bytes_to_bits(payload)
        return self.encode_bits(cover, bits, framing=framing, net_bits=8 * len(payload))

    def encode_bits(self, cover: str, bits: Sequence[int], framing: str = "raw", net_bits: int | None = None) -> EncodeResult:
        self.check_cover(cover)
        cap = self.capacity_bits(cover)
        if len(bits) > cap:
            raise CapacityExceeded(f"{self.family}: need {len(bits)} bits, cover holds {cap}")
        text, changed = self.embed_bits(cover, bits)
        return EncodeResult(
            text=text,
            family=self.family,
            encoder_version=self.version,
            framing=framing,
            payload_bits_net=len(bits) if net_bits is None else net_bits,
            payload_bits_total=len(bits),
            carrier_units=cap,
            changed_units=changed,
            config=self.config(),
        )

    def decode(self, text: str, framing: str | None = None, n_bits: int | None = None) -> bytes:
        framing = framing or self.default_framing
        bits = self.read_bits(text)
        if framing == "compact":
            return unframe_compact(bits)
        if n_bits is None:
            n_bits = len(bits) - len(bits) % 8
        if n_bits <= 0 or len(bits) < n_bits:
            raise ExtractionFailure(f"{self.family}: {len(bits)} bits readable, {n_bits} requested")
        return bits_to_bytes(bits[:n_bits] + [0] * (-n_bits % 8))


# ------------------------------------------------------------ zero-width
_GAP = re.compile(r"(?<=\S) (?=\S)")


class ZeroWidthEncoder(TextEncoder):
    """Zero-width characters as binary or quaternary symbols.

    placement="block": all symbols inserted after the first word.
    placement="spread": one symbol before each of the first word gaps.
    """

    ALPHABETS = {
        "binary": ["​", "‌"],
        "quaternary": ["​", "‌", "‍", "⁠"],
    }

    def __init__(self, alphabet: str = "binary", placement: str = "block"):
        self.alphabet_name = alphabet
        self.symbols = self.ALPHABETS[alphabet]
        self.bps = 1 if alphabet == "binary" else 2
        self.placement = placement
        self.family = f"zero_width_{alphabet}" + ("" if placement == "block" else "_spread")

    def config(self) -> dict[str, Any]:
        return {"alphabet": self.alphabet_name, "placement": self.placement}

    def check_cover(self, cover: str) -> None:
        if any(s in cover for s in self.symbols):
            raise UnsupportedInput("cover already contains symbols of this alphabet")

    def capacity_bits(self, cover: str) -> int:
        if self.placement == "block":
            return 8 * 4096
        return len(_GAP.findall(cover)) * self.bps

    def _symbols_for(self, bits: Sequence[int]) -> list[str]:
        bits = list(bits) + [0] * (-len(bits) % self.bps)
        out = []
        for i in range(0, len(bits), self.bps):
            v = 0
            for b in bits[i : i + self.bps]:
                v = (v << 1) | b
            out.append(self.symbols[v])
        return out

    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        syms = self._symbols_for(bits)
        if self.placement == "block":
            m = _GAP.search(cover)
            pos = m.start() if m else len(cover)
            return cover[:pos] + "".join(syms) + cover[pos:], len(syms)
        gaps = [m.start() for m in _GAP.finditer(cover)][: len(syms)]
        out, prev = [], 0
        for g, s in zip(gaps, syms):
            out.append(cover[prev:g])
            out.append(s)
            prev = g
        out.append(cover[prev:])
        return "".join(out), len(syms)

    def read_bits(self, text: str) -> list[int]:
        idx = {s: i for i, s in enumerate(self.symbols)}
        bits: list[int] = []
        for ch in text:
            if ch in idx:
                v = idx[ch]
                bits.extend((v >> (self.bps - 1 - k)) & 1 for k in range(self.bps))
        return bits


class UnicodeTagEncoder(TextEncoder):
    """Payload nibbles as invisible TAG hex digits (U+E0030..U+E0066).

    Mirrors 'ASCII smuggling' with Unicode tag characters.
    """

    family = "unicode_tags"
    _HEX = "0123456789abcdef"

    def check_cover(self, cover: str) -> None:
        if any(0xE0000 <= ord(c) <= 0xE007F for c in cover):
            raise UnsupportedInput("cover already contains tag characters")

    def capacity_bits(self, cover: str) -> int:
        return 8 * 4096

    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        bits = list(bits) + [0] * (-len(bits) % 4)
        tags = []
        for i in range(0, len(bits), 4):
            v = bits[i] << 3 | bits[i + 1] << 2 | bits[i + 2] << 1 | bits[i + 3]
            tags.append(chr(0xE0000 + ord(self._HEX[v])))
        m = _GAP.search(cover)
        pos = m.start() if m else len(cover)
        return cover[:pos] + "".join(tags) + cover[pos:], len(tags)

    def read_bits(self, text: str) -> list[int]:
        bits: list[int] = []
        for ch in text:
            cp = ord(ch)
            if 0xE0000 <= cp <= 0xE007F:
                c = chr(cp - 0xE0000)
                if c in self._HEX:
                    v = self._HEX.index(c)
                    bits.extend((v >> k) & 1 for k in (3, 2, 1, 0))
        return bits


# ------------------------------------------------------------- whitespace
_TRAIL = re.compile(r"[ \t]+$", re.M)


class TrailingWhitespaceEncoder(TextEncoder):
    """SNOW-like: each non-blank line ends with `bits_per_line` symbols,
    space = 0, tab = 1."""

    family = "trailing_whitespace"

    def __init__(self, bits_per_line: int = 3):
        self.bpl = bits_per_line

    def config(self) -> dict[str, Any]:
        return {"bits_per_line": self.bpl}

    def check_cover(self, cover: str) -> None:
        if _TRAIL.search(cover.replace("\r\n", "\n")):
            raise UnsupportedInput("cover already has trailing whitespace")

    def _content_lines(self, text: str) -> list[int]:
        return [i for i, ln in enumerate(text.split("\n")) if ln.strip()]

    def capacity_bits(self, cover: str) -> int:
        return len(self._content_lines(cover)) * self.bpl

    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        lines = cover.split("\n")
        bits = list(bits)
        changed = 0
        for li in self._content_lines(cover):
            if not bits:
                break
            chunk, bits = bits[: self.bpl], bits[self.bpl :]
            chunk += [0] * (self.bpl - len(chunk))
            cr = lines[li].endswith("\r")
            body = lines[li][:-1] if cr else lines[li]
            lines[li] = body + "".join("\t" if b else " " for b in chunk) + ("\r" if cr else "")
            changed += len(chunk)
        return "\n".join(lines), changed

    def read_bits(self, text: str) -> list[int]:
        bits: list[int] = []
        for ln in re.split(r"\r\n|\r|\n", text):
            m = re.search(r"[ \t]+$", ln)
            if m and ln.strip():
                bits.extend(1 if c == "\t" else 0 for c in m.group(0))
        return bits


class InterwordSpacingEncoder(TextEncoder):
    """Single space = 0, double space = 1 between consecutive words."""

    family = "interword_spacing"

    def check_cover(self, cover: str) -> None:
        if re.search(r"(?<=\S) {2,}(?=\S)", cover):
            raise UnsupportedInput("cover already contains multi-space gaps")

    def capacity_bits(self, cover: str) -> int:
        return len(_GAP.findall(cover))

    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        it = iter(bits)
        changed = 0

        def rep(m: re.Match[str]) -> str:
            nonlocal changed
            b = next(it, None)
            if b == 1:
                changed += 1
                return "  "
            return " "

        return _GAP.sub(rep, cover), changed

    def read_bits(self, text: str) -> list[int]:
        return [1 if len(m.group(1)) >= 2 else 0 for m in re.finditer(r"(?<=\S)( +)(?=\S)", text)]


class UnicodeSpaceEncoder(TextEncoder):
    """ASCII space = 0, a look-alike Unicode space = 1 (default NO-BREAK SPACE)."""

    family = "unicode_space"

    def __init__(self, space: str = " "):
        self.space = space

    def config(self) -> dict[str, Any]:
        return {"space": f"U+{ord(self.space):04X}"}

    def check_cover(self, cover: str) -> None:
        if self.space in cover:
            raise UnsupportedInput(f"cover already contains U+{ord(self.space):04X}")

    def capacity_bits(self, cover: str) -> int:
        return len(_GAP.findall(cover))

    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        it = iter(bits)
        changed = 0

        def rep(m: re.Match[str]) -> str:
            nonlocal changed
            if next(it, None) == 1:
                changed += 1
                return self.space
            return " "

        return _GAP.sub(rep, cover), changed

    def read_bits(self, text: str) -> list[int]:
        pat = re.compile(f"(?<=\\S)([ {re.escape(self.space)}])(?=\\S)")
        return [1 if m.group(1) == self.space else 0 for m in pat.finditer(text)]


class HomoglyphEncoder(TextEncoder):
    """Eligible Latin lowercase letter kept = 0, Cyrillic look-alike = 1."""

    family = "homoglyph"

    def __init__(self, letters: str = "aceiojpsxy"):
        self.map = {c: LATIN_TO_CYRILLIC[c] for c in letters}
        self.rev = {v: k for k, v in self.map.items()}

    def config(self) -> dict[str, Any]:
        return {"letters": "".join(self.map)}

    def check_cover(self, cover: str) -> None:
        if any(c in self.rev for c in cover):
            raise UnsupportedInput("cover already contains Cyrillic look-alikes")

    def capacity_bits(self, cover: str) -> int:
        return sum(1 for c in cover if c in self.map)

    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        out, it, changed = [], iter(bits), 0
        for c in cover:
            if c in self.map:
                b = next(it, None)
                if b == 1:
                    out.append(self.map[c])
                    changed += 1
                    continue
            out.append(c)
        return "".join(out), changed

    def read_bits(self, text: str) -> list[int]:
        return [1 if c in self.rev else 0 for c in text if c in self.map or c in self.rev]


# ---------------------------------------------------------------- synonyms
_TOKEN = re.compile(r"[A-Za-z]+")


def load_synonym_pairs(path: str | None = None) -> list[tuple[str, str]]:
    if path is None:
        raw = resources.files("text_analysis").joinpath("resources/synonyms_en.txt").read_text("utf-8")
    else:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
    pairs: list[tuple[str, str]] = []
    seen: dict[str, int] = {}
    for line_no, line in enumerate(raw.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.lower().split()
        if len(parts) != 2:
            raise ValueError(f"synonym line {line_no}: expected 2 words, got {parts}")
        for w in parts:
            if w in seen:
                raise ValueError(f"synonym line {line_no}: {w!r} already used on line {seen[w]}")
            seen[w] = line_no
        pairs.append((parts[0], parts[1]))
    return pairs


def split_synonym_pairs(
    pairs: Sequence[tuple[str, str]], salt: str = "dict-v1", fraction_a: float = 0.5
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Deterministic split of the dictionary into A (familiar) / B (held-out)."""
    a, b = [], []
    for p in pairs:
        h = int.from_bytes(hashlib.sha256(f"{salt}:{p[0]}".encode()).digest()[:4], "big") / 2**32
        (a if h < fraction_a else b).append(p)
    return a, b


def _match_case(template: str, word: str) -> str:
    if template.isupper() and len(template) > 1:
        return word.upper()
    if template[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


class SynonymEncoder(TextEncoder):
    """Each occurrence of a dictionary word is a 1-bit slot: bit b -> pair[b].

    Indefinite articles directly before a substituted word are corrected
    (a/an) so the generator does not leave a trivial grammatical artefact.
    """

    channel = "linguistic"
    default_framing = "raw"

    def __init__(self, pairs: Sequence[tuple[str, str]] | None = None, name: str = "synonym"):
        self.pairs = list(pairs) if pairs is not None else load_synonym_pairs()
        self.family = name
        self.index: dict[str, tuple[int, int]] = {}
        for pi, (w0, w1) in enumerate(self.pairs):
            self.index[w0] = (pi, 0)
            self.index[w1] = (pi, 1)

    def config(self) -> dict[str, Any]:
        digest = hashlib.sha256("|".join(f"{a},{b}" for a, b in self.pairs).encode()).hexdigest()[:16]
        return {"n_pairs": len(self.pairs), "dictionary_sha256_16": digest}

    def capacity_bits(self, cover: str) -> int:
        return sum(1 for m in _TOKEN.finditer(cover) if m.group(0).lower() in self.index)

    def embed_bits(self, cover: str, bits: Sequence[int]) -> tuple[str, int]:
        it = iter(bits)
        out: list[str] = []
        prev_end = 0
        changed = 0
        for m in _TOKEN.finditer(cover):
            w = m.group(0)
            key = w.lower()
            if key not in self.index:
                continue
            b = next(it, None)
            if b is None:
                break
            pi, cur = self.index[key]
            if b == cur:
                continue
            new = _match_case(w, self.pairs[pi][b])
            segment = cover[prev_end : m.start()]
            segment = _fix_article(segment, new)
            out.append(segment)
            out.append(new)
            prev_end = m.end()
            changed += 1
        out.append(cover[prev_end:])
        return "".join(out), changed

    def read_bits(self, text: str) -> list[int]:
        return [self.index[m.group(0).lower()][1] for m in _TOKEN.finditer(text) if m.group(0).lower() in self.index]


_ARTICLE = re.compile(r"\b(a|an|A|An|AN)(\s+)$")


def _fix_article(segment: str, next_word: str) -> str:
    m = _ARTICLE.search(segment)
    if not m:
        return segment
    vowel = next_word[:1].lower() in "aeiou"
    art = m.group(1)
    want = "an" if vowel else "a"
    if art.isupper() and len(art) > 1:
        want = want.upper()
    elif art[0].isupper():
        want = want.capitalize()
    return segment[: m.start(1)] + want + m.group(2)


# ---------------------------------------------------------------- registry
FAMILIES: dict[str, Callable[[], TextEncoder]] = {
    "zero_width_binary": lambda: ZeroWidthEncoder("binary", "block"),
    "zero_width_quaternary": lambda: ZeroWidthEncoder("quaternary", "block"),
    "zero_width_binary_spread": lambda: ZeroWidthEncoder("binary", "spread"),
    "unicode_tags": UnicodeTagEncoder,
    "trailing_whitespace": TrailingWhitespaceEncoder,
    "interword_spacing": InterwordSpacingEncoder,
    "unicode_space": UnicodeSpaceEncoder,
    "homoglyph": HomoglyphEncoder,
    "synonym": SynonymEncoder,
}


def get_encoder(family: str) -> TextEncoder:
    try:
        return FAMILIES[family]()
    except KeyError as exc:
        raise UnsupportedInput(f"unknown family {family!r}; known: {sorted(FAMILIES)}") from exc

"""Raw text evidence: preserve bytes and code points before any normalisation.

`TextEvidence` is immutable. The character inspector works on `.text`, which is
the exact decoded code-point sequence (BOM, CR/LF, zero-width characters and
unusual spaces all kept). Model representations are *derived* copies produced
by `model_view()` and never replace the evidence copy.
"""

from __future__ import annotations

import codecs
import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from common.errors import UnsupportedInput

from .unicode_tables import CONFUSABLE_TO_LATIN, script_of

_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)

# Characters removed from the *model view* only (format/invisible controls).
_MODEL_STRIP = re.compile(
    "[­͏؜ᅟᅠ឴឵᠋-᠏​-‏"
    "‪-‮⁠-⁤⁦-⁯ㅤ︀-️﻿ﾠ"
    "\U000e0000-\U000e007f\U000e0100-\U000e01ef]"
)
_SPACE_LIKE = re.compile("[   -   　\t]")
_MULTISPACE = re.compile(r"[ ]{2,}")
_TRAILING_WS = re.compile(r"[ \t]+$", re.M)
_WORD = re.compile(r"\w+")
_CONFUSABLE_TABLE = str.maketrans(CONFUSABLE_TO_LATIN)


def _fold_mixed_script_word(m: re.Match[str]) -> str:
    """Map Cyrillic/Greek look-alikes to Latin inside words that contain Latin."""
    w = m.group(0)
    if any(c in CONFUSABLE_TO_LATIN for c in w) and any(script_of(c) == "latin" for c in w):
        return w.translate(_CONFUSABLE_TABLE)
    return w


@dataclass(frozen=True)
class TextEvidence:
    raw_bytes: bytes
    text: str  # exact decoded code points; no normalisation
    encoding: str
    had_bom: bool
    sha256: str
    source_path: str | None = None

    # ------------------------------------------------------------------ io
    @classmethod
    def from_bytes(
        cls, data: bytes, encoding: str = "utf-8", source_path: str | None = None
    ) -> "TextEvidence":
        """Decode with an explicit encoding; never silently replace bytes.

        A leading BOM is detected and kept in `.text` (as U+FEFF) so that the
        inspector can report it; it is benign at offset 0.
        """
        enc = encoding.lower().replace("_", "-")
        had_bom = False
        for bom, bom_enc in _BOMS:
            if data.startswith(bom):
                had_bom = True
                if enc in ("utf-8", "utf8", "utf-8-sig") and bom_enc != "utf-8":
                    raise UnsupportedInput(
                        f"file starts with a {bom_enc} BOM but encoding {encoding!r} was requested"
                    )
                break
        if enc == "utf-8-sig":
            enc = "utf-8"  # keep BOM as a code point in the evidence copy
        try:
            text = data.decode(enc, errors="strict")
        except UnicodeDecodeError as exc:
            raise UnsupportedInput(
                f"bytes are not valid {encoding} at offset {exc.start}: {data[exc.start:exc.start+8]!r}"
            ) from exc
        except LookupError as exc:
            raise UnsupportedInput(f"unknown encoding {encoding!r}") from exc
        if len(text) >= 8 and text.count("\x00") / len(text) > 0.2:
            raise UnsupportedInput(
                f"{text.count(chr(0))} NUL characters ({text.count(chr(0)) / len(text):.0%}) after decoding as "
                f"{encoding}: the file is probably UTF-16/32 without a BOM; pass --encoding utf-16-le (or -be)"
            )
        return cls(
            raw_bytes=data,
            text=text,
            encoding=enc,
            had_bom=had_bom,
            sha256=hashlib.sha256(data).hexdigest(),
            source_path=source_path,
        )

    @classmethod
    def from_file(cls, path: str | Path, encoding: str = "utf-8") -> "TextEvidence":
        p = Path(path)
        if not p.is_file():
            raise UnsupportedInput(f"not a file: {p}")
        return cls.from_bytes(p.read_bytes(), encoding=encoding, source_path=str(p))

    @classmethod
    def from_str(cls, text: str) -> "TextEvidence":
        """For in-memory use (tests, generators). Bytes are the UTF-8 encoding."""
        return cls.from_bytes(text.encode("utf-8"), "utf-8")

    # ----------------------------------------------------------- derived
    @property
    def n_bytes(self) -> int:
        return len(self.raw_bytes)

    @property
    def n_codepoints(self) -> int:
        return len(self.text)

    def line_ending_counts(self) -> dict[str, int]:
        crlf = self.text.count("\r\n")
        return {
            "crlf": crlf,
            "lf": self.text.count("\n") - crlf,
            "cr": self.text.count("\r") - crlf,
        }


def model_view(text: str, *, lowercase: bool = False) -> str:
    """Representation for linguistic models -- a derived copy, never evidence.

    NFKC-normalises, removes invisible/format controls, maps unusual spaces to
    ASCII space, collapses runs of spaces and strips trailing whitespace. This
    deliberately removes every character-level channel so that the linguistic
    path is independent of the character path.
    """
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = _MODEL_STRIP.sub("", t)
    t = unicodedata.normalize("NFKC", t)
    t = _WORD.sub(_fold_mixed_script_word, t)
    t = _SPACE_LIKE.sub(" ", t)
    t = _MULTISPACE.sub(" ", t)
    t = _TRAILING_WS.sub("", t)
    if lowercase:
        t = t.lower()
    return t.strip()

"""Code-point classes used by the character inspector and the encoders."""

from __future__ import annotations

import unicodedata

# category -> explicit code points / ranges (inclusive)
_SPECIAL_RANGES: list[tuple[int, int, str]] = [
    (0x200B, 0x200B, "zero_width"),  # ZERO WIDTH SPACE
    (0x200C, 0x200C, "zero_width"),  # ZERO WIDTH NON-JOINER
    (0x200D, 0x200D, "zero_width"),  # ZERO WIDTH JOINER
    (0x2060, 0x2060, "zero_width"),  # WORD JOINER
    (0x2061, 0x2064, "zero_width"),  # invisible math operators
    (0xFEFF, 0xFEFF, "zero_width"),  # BOM / ZWNBSP
    (0x180E, 0x180E, "zero_width"),  # MONGOLIAN VOWEL SEPARATOR
    (0x034F, 0x034F, "zero_width"),  # COMBINING GRAPHEME JOINER
    (0x200E, 0x200F, "bidi_control"),  # LRM, RLM
    (0x061C, 0x061C, "bidi_control"),  # ARABIC LETTER MARK
    (0x202A, 0x202E, "bidi_control"),  # embeddings/overrides
    (0x2066, 0x2069, "bidi_control"),  # isolates
    (0x206A, 0x206F, "deprecated_format"),
    (0xE0000, 0xE007F, "tag"),
    (0xFE00, 0xFE0F, "variation_selector"),
    (0xE0100, 0xE01EF, "variation_selector"),
    (0x180B, 0x180D, "variation_selector"),  # Mongolian FVS
    (0x180F, 0x180F, "variation_selector"),
    (0x00A0, 0x00A0, "unusual_space"),
    (0x1680, 0x1680, "unusual_space"),
    (0x2000, 0x200A, "unusual_space"),
    (0x202F, 0x202F, "unusual_space"),
    (0x205F, 0x205F, "unusual_space"),
    (0x3000, 0x3000, "unusual_space"),
    (0x00AD, 0x00AD, "soft_hyphen"),
    (0x115F, 0x1160, "filler"),
    (0x3164, 0x3164, "filler"),
    (0xFFA0, 0xFFA0, "filler"),
    (0x17B4, 0x17B5, "filler"),
    (0x0640, 0x0640, "kashida"),  # ARABIC TATWEEL
    (0xE000, 0xF8FF, "private_use"),
    (0xF0000, 0xFFFFD, "private_use"),
    (0x100000, 0x10FFFD, "private_use"),
]

INVISIBLE_CATEGORIES = {
    "zero_width",
    "bidi_control",
    "deprecated_format",
    "tag",
    "variation_selector",
    "filler",
    "soft_hyphen",
}


def special_category(ch: str) -> str | None:
    cp = ord(ch)
    if cp < 0x80:
        if cp < 0x20 and ch not in "\t\n\r":
            return "control"
        if cp == 0x7F:
            return "control"
        return None
    if 0x80 <= cp <= 0x9F:
        return "control"
    for lo, hi, cat in _SPECIAL_RANGES:
        if lo <= cp <= hi:
            return cat
    return None


def char_name(ch: str) -> str:
    try:
        return unicodedata.name(ch)
    except ValueError:
        return f"U+{ord(ch):04X}"


# ----------------------------------------------------------------- scripts
_SCRIPT_RANGES: list[tuple[int, int, str]] = [
    (0x0041, 0x024F, "latin"),
    (0x1E00, 0x1EFF, "latin"),
    (0x0370, 0x03FF, "greek"),
    (0x0400, 0x052F, "cyrillic"),
    (0x0590, 0x05FF, "hebrew"),
    (0x0600, 0x06FF, "arabic"),
    (0x0750, 0x077F, "arabic"),
    (0x08A0, 0x08FF, "arabic"),
    (0xFB50, 0xFDFF, "arabic"),
    (0xFE70, 0xFEFE, "arabic"),
    (0x0900, 0x0DFF, "indic"),  # Devanagari .. Sinhala
    (0x0E00, 0x0E7F, "thai"),
    (0x0E80, 0x0EFF, "lao"),
    (0x0F00, 0x0FFF, "tibetan"),
    (0x1000, 0x109F, "myanmar"),
    (0x1780, 0x17FF, "khmer"),
    (0x1100, 0x11FF, "hangul"),
    (0xAC00, 0xD7AF, "hangul"),
    (0x3040, 0x30FF, "kana"),
    (0x3400, 0x9FFF, "cjk"),
    (0x20000, 0x2FFFF, "cjk"),
]

RTL_SCRIPTS = {"arabic", "hebrew"}
JOINING_SCRIPTS = {"arabic", "indic"}  # ZWJ/ZWNJ are orthographic here
BREAK_HINT_SCRIPTS = {"thai", "lao", "khmer", "myanmar", "tibetan", "cjk", "kana"}


def script_of(ch: str) -> str | None:
    if not ch:
        return None
    cp = ord(ch)
    if (0x41 <= cp <= 0x5A) or (0x61 <= cp <= 0x7A):
        return "latin"
    if cp < 0xC0:
        return None
    for lo, hi, s in _SCRIPT_RANGES:
        if lo <= cp <= hi:
            if s == "latin" and not ch.isalpha():
                return None
            return s
    return None


# ------------------------------------------------------------------- emoji
_EMOJI_RANGES = [
    (0x1F000, 0x1FAFF),  # pictographs, emoticons, transport, symbols ext.
    (0x2600, 0x27BF),  # misc symbols, dingbats
    (0x2300, 0x23FF),  # misc technical (watch, hourglass ...)
    (0x2B00, 0x2BFF),
    (0x2190, 0x21FF),  # arrows (some have emoji presentation)
    (0x2000, 0x206F),  # handled by caller: only !! ?! etc.
    (0x3030, 0x303D),
    (0x3297, 0x3299),
    (0x00A9, 0x00A9),
    (0x00AE, 0x00AE),
    (0x2122, 0x2122),
]
EMOJI_MODIFIERS = range(0x1F3FB, 0x1F400)  # skin tones
GENDER_SIGNS = {0x2640, 0x2642, 0x2695, 0x2696, 0x2708, 0x2764}


def is_emoji_like(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch)
    if cp in (0x203C, 0x2049):
        return True
    if 0x2000 <= cp <= 0x206F:
        return False
    return any(lo <= cp <= hi for lo, hi in _EMOJI_RANGES)


def is_keycap_base(ch: str) -> bool:
    return ch in "0123456789#*"


# --------------------------------------------------------------- homoglyphs
# Latin -> visually confusable Cyrillic (used by the homoglyph encoder).
LATIN_TO_CYRILLIC = {
    "a": "а", "c": "с", "e": "е", "i": "і", "j": "ј",
    "o": "о", "p": "р", "s": "ѕ", "x": "х", "y": "у",
    "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н",
    "I": "І", "J": "Ј", "K": "К", "M": "М", "O": "О",
    "P": "Р", "S": "Ѕ", "T": "Т", "X": "Х", "Y": "Ү",
}
CYRILLIC_TO_LATIN = {v: k for k, v in LATIN_TO_CYRILLIC.items()}
# Greek confusables are folded for the model view and flagged by the inspector.
GREEK_TO_LATIN = {
    "ο": "o", "Ο": "O", "Α": "A", "Β": "B", "Ε": "E",
    "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M",
    "Ν": "N", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
    "ν": "v",
}
CONFUSABLE_TO_LATIN = {**CYRILLIC_TO_LATIN, **GREEK_TO_LATIN}

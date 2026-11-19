"""Character-based inspector: describes code points, invisible characters,
spacing and insertion patterns in the *evidence copy* of a text.

The inspector only reports facts and benign explanations. It never decides
whether a secret exists (see `char_detector`) and never extracts payloads
(see `encoders`).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from .evidence import TextEvidence
from .unicode_tables import (
    BREAK_HINT_SCRIPTS,
    CONFUSABLE_TO_LATIN,
    EMOJI_MODIFIERS,
    GENDER_SIGNS,
    INVISIBLE_CATEGORIES,
    JOINING_SCRIPTS,
    RTL_SCRIPTS,
    char_name,
    is_emoji_like,
    is_keycap_base,
    script_of,
    special_category,
)

INSPECTOR_VERSION = "0.1.0"

_SENTENCE_END = set(".!?:;。؟")
_FRENCH_PUNCT = set(";:!?»%›")
_DASHES = set("–—‒")
_WORD_RE = re.compile(r"\w+")
_TRAIL_RE = re.compile("[ \t  -   　]+$")
_GAP_RE = re.compile(r"(?<=\S)( +)(?=\S)")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


@dataclass
class SpecialChar:
    offset: int
    line: int
    col: int
    codepoint: str  # "U+200B"
    name: str
    category: str
    benign_reason: str | None
    context: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InspectionReport:
    inspector_version: str
    stats: dict[str, Any]
    specials: list[SpecialChar] = field(default_factory=list)
    spacing: dict[str, Any] = field(default_factory=dict)
    patterns: dict[str, Any] = field(default_factory=dict)
    mixed_script_words: list[dict[str, Any]] = field(default_factory=list)

    @property
    def unexplained(self) -> list[SpecialChar]:
        return [s for s in self.specials if s.benign_reason is None]

    def to_dict(self, max_specials: int = 200) -> dict[str, Any]:
        d = {
            "inspector_version": self.inspector_version,
            "stats": self.stats,
            "spacing": self.spacing,
            "patterns": self.patterns,
            "mixed_script_words": self.mixed_script_words[:50],
            "specials_total": len(self.specials),
            "specials": [s.to_dict() for s in self.specials[:max_specials]],
        }
        return d


# ------------------------------------------------------------------ helpers
def escape_visible(s: str) -> str:
    """Render invisible/special characters as <U+XXXX> for human review."""
    out = []
    for ch in s:
        if ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif special_category(ch) is not None:
            out.append(f"<U+{ord(ch):04X}>")
        else:
            out.append(ch)
    return "".join(out)


def _skip_invisible(text: str, i: int, step: int) -> str:
    """Nearest neighbour in direction `step` that is not an invisible char,
    variation selector or emoji modifier."""
    j = i + step
    while 0 <= j < len(text):
        ch = text[j]
        cat = special_category(ch)
        if cat in INVISIBLE_CATEGORIES or ord(ch) in EMOJI_MODIFIERS:
            j += step
            continue
        return ch
    return ""


_RGI_SUBDIVISIONS = {"gbeng", "gbsct", "gbwls"}
# Arabic-script letters that join only to the right; ZWNJ after them is invisible.
_RIGHT_JOINING = set("اآأإدذرزژوؤۀ")


def _is_invisible(ch: str) -> bool:
    return bool(ch) and special_category(ch) in INVISIBLE_CATEGORIES


def _emoji_component(ch: str) -> bool:
    """VS16/VS15 or a skin-tone modifier inside an emoji sequence."""
    return bool(ch) and (ord(ch) in (0xFE0E, 0xFE0F) or ord(ch) in EMOJI_MODIFIERS)


_EMOJI_GLUE = {"︎", "️", "‍"}


def _is_virama(ch: str) -> bool:
    if not ch:
        return False
    name = char_name(ch)
    return "VIRAMA" in name or "AL-LAKUNA" in name


def _benign_reason(text: str, i: int, cat: str, has_rtl: bool) -> str | None:
    ch = text[i]
    cp = ord(ch)
    prev_raw = text[i - 1] if i > 0 else ""
    next_raw = text[i + 1] if i + 1 < len(text) else ""
    prev = _skip_invisible(text, i, -1)
    nxt = _skip_invisible(text, i, +1)
    ps, ns = script_of(prev), script_of(nxt)

    if cp == 0xFEFF and i == 0:
        return "byte_order_mark_at_start"

    # An invisible character adjacent to another invisible character is never
    # given a benign explanation (runs are an insertion pattern). The only
    # legitimate adjacency is VS15/VS16 next to ZWJ inside an emoji sequence.
    if cat in INVISIBLE_CATEGORIES and cat != "tag":
        for nb in (prev_raw, next_raw):
            if _is_invisible(nb) and not ({ch, nb} <= _EMOJI_GLUE and ch != nb):
                return None

    if cp == 0x200D:  # ZWJ
        if (is_emoji_like(prev_raw) or _emoji_component(prev_raw)) and (
            is_emoji_like(next_raw) or ord(next_raw or "\0") in GENDER_SIGNS
        ) and is_emoji_like(prev):
            return "emoji_zwj_sequence"
        if _is_virama(prev_raw) or _is_virama(next_raw):
            return "indic_virama_joiner"  # conjunct/half-form control (all 184 corpus cases)
        return None  # ZWJ never occurs in Persian/Arabic corpus text

    if cp == 0x200C:  # ZWNJ
        if _is_virama(prev_raw) or _is_virama(next_raw):
            return "indic_virama_joiner"
        if (
            script_of(prev_raw) == "arabic" and prev_raw.isalpha() and prev_raw not in _RIGHT_JOINING
            and script_of(next_raw) == "arabic" and next_raw.isalpha()
        ):
            # Persian "می‌خواهم": after a letter that joins leftwards; a ZWNJ after a
            # right-joining letter (ا د ذ ر ز ژ و) has no visible effect.
            return "arabic_zwnj_orthography"
        return None

    if cp == 0x200B:  # ZWSP
        if ps in BREAK_HINT_SCRIPTS or ns in BREAK_HINT_SCRIPTS:
            return "line_break_hint_in_unspaced_script"
        if prev_raw in "/._-=&?" and prev_raw != "":
            return "url_or_identifier_break_hint"
        return None

    if cp == 0x2060:  # word joiner
        if prev_raw in _DASHES or next_raw in _DASHES:
            return "no_break_around_dash"
        return None

    if cat == "variation_selector":
        if cp in (0xFE0E, 0xFE0F) and (
            is_emoji_like(prev_raw) or is_keycap_base(prev_raw) or ord(prev_raw or "\0") in GENDER_SIGNS
        ):
            return "emoji_presentation_selector"
        if cp >= 0xE0100 and script_of(prev_raw) == "cjk":
            return "ideographic_variation_sequence"
        if 0x180B <= cp <= 0x180F and 0x1800 <= ord(prev_raw or "\0") <= 0x18AF:
            return "mongolian_variation"
        return None

    if cat == "tag":
        # Only the three RGI subdivision flags (England, Scotland, Wales):
        # U+1F3F4 + tag letters "gbeng"/"gbsct"/"gbwls" + CANCEL TAG.
        j = i
        while j > 0 and 0xE0000 <= ord(text[j - 1]) <= 0xE007F:
            j -= 1
        k = i
        while k + 1 < len(text) and 0xE0000 <= ord(text[k + 1]) <= 0xE007F:
            k += 1
        letters = "".join(chr(ord(c) - 0xE0000) for c in text[j:k])
        if j > 0 and ord(text[j - 1]) == 0x1F3F4 and ord(text[k]) == 0xE007F and letters in _RGI_SUBDIVISIONS:
            return "emoji_subdivision_flag"
        return None

    if cat == "bidi_control":
        if cp in (0x200E, 0x200F, 0x061C) and has_rtl:
            return "directional_mark_in_bidirectional_text"
        if has_rtl and cp in (0x2066, 0x2067, 0x2068, 0x2069, 0x202A, 0x202B, 0x202C):
            return "directional_isolate_in_bidirectional_text"
        return None

    if cat == "unusual_space":
        if cp in (0x00A0, 0x202F, 0x2009, 0x2007):
            if nxt in _FRENCH_PUNCT or prev == "«":
                return "french_punctuation_spacing"
            if prev.isdigit() and (nxt.isdigit() or nxt.isalpha() or nxt in "%€$£°"):
                return "number_unit_or_digit_grouping"
            if nxt.isdigit() and prev.isalpha() and len(_word_before(text, i)) <= 4:
                return "abbreviation_number_binding"  # "p. 12", "No. 5"
            if prev == "." and len(_word_before(text, i)) <= 3:
                return "abbreviation_binding"  # "Dr. Smith"
            if prev in _DASHES or nxt in _DASHES:
                return "dash_spacing"
            if prev in _SENTENCE_END and next_raw == " ":
                return "html_nbsp_sentence_spacing"  # ".&nbsp; Next"
        if cp in (0x2002, 0x2003, 0x2009, 0x200A) and (prev in _DASHES or nxt in _DASHES):
            return "dash_spacing"
        if cp == 0x3000 and (ps in BREAK_HINT_SCRIPTS or ns in BREAK_HINT_SCRIPTS):
            return "ideographic_space_in_cjk_text"
        return None

    if cat == "soft_hyphen":
        if len(_word_around(text, i)) >= 8:
            return "hyphenation_hint_in_long_word"
        return None

    if cat == "kashida":
        if ps == "arabic" and ns == "arabic":
            return "arabic_kashida_justification"
        return None

    if cat == "filler" and cp in (0x115F, 0x1160) and (ps == "hangul" or ns == "hangul"):
        return "hangul_jamo_filler"

    return None


def _word_before(text: str, i: int) -> str:
    j = i - 1
    while j >= 0 and text[j] == ".":
        j -= 1
    end = j + 1
    while j >= 0 and text[j].isalnum():
        j -= 1
    return text[j + 1 : end]


def _word_around(text: str, i: int) -> str:
    a = i - 1
    while a >= 0 and (text[a].isalpha() or text[a] == "­"):
        a -= 1
    b = i + 1
    while b < len(text) and (text[b].isalpha() or text[b] == "­"):
        b += 1
    return text[a + 1 : b].replace("­", "")


def _entropy(symbols: list[str]) -> float:
    if not symbols:
        return 0.0
    c = Counter(symbols)
    n = len(symbols)
    return -sum(v / n * math.log2(v / n) for v in c.values())


# ----------------------------------------------------------------- inspect
def inspect_text(ev: TextEvidence | str, context_chars: int = 12) -> InspectionReport:
    if isinstance(ev, str):
        ev = TextEvidence.from_str(ev)
    text = ev.text

    # --- code point / script statistics --------------------------------
    scripts: Counter[str] = Counter()
    emoji = 0
    letters = 0
    for ch in text:
        s = script_of(ch)
        if s:
            scripts[s] += 1
            letters += 1
        elif is_emoji_like(ch):
            emoji += 1
    has_rtl = any(scripts[s] for s in RTL_SCRIPTS)
    words = _WORD_RE.findall(text)

    # line index for offsets
    line_starts = [0] + [m.end() for m in _LINE_BREAK.finditer(text)]

    def line_col(off: int) -> tuple[int, int]:
        lo, hi = 0, len(line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if line_starts[mid] <= off:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1, off - line_starts[lo] + 1

    # --- special characters -------------------------------------------
    specials: list[SpecialChar] = []
    for i, ch in enumerate(text):
        cat = special_category(ch)
        if cat is None:
            continue
        reason = _benign_reason(text, i, cat, has_rtl)
        ln, col = line_col(i)
        a, b = max(0, i - context_chars), min(len(text), i + context_chars + 1)
        specials.append(
            SpecialChar(
                offset=i,
                line=ln,
                col=col,
                codepoint=f"U+{ord(ch):04X}",
                name=char_name(ch),
                category=cat,
                benign_reason=reason,
                context=escape_visible(text[a:b]),
            )
        )

    # --- insertion patterns over unexplained invisible characters -------
    unexpl_inv = [s for s in specials if s.benign_reason is None and s.category in INVISIBLE_CATEGORIES]
    runs: list[int] = []
    run = 0
    last = -2
    for s in unexpl_inv:
        run = run + 1 if s.offset == last + 1 else 1
        if run == 1:
            runs.append(1)
        else:
            runs[-1] = run
        last = s.offset
    symbols = [s.codepoint for s in unexpl_inv]
    at_boundary = 0
    inside_word = 0
    for s in unexpl_inv:
        p = text[s.offset - 1] if s.offset > 0 else ""
        n = text[s.offset + 1] if s.offset + 1 < len(text) else ""
        if p.isalnum() and n.isalnum():
            inside_word += 1
        elif p.isspace() or n.isspace() or not p or not n:
            at_boundary += 1
    span = (unexpl_inv[-1].offset - unexpl_inv[0].offset + 1) if unexpl_inv else 0
    patterns = {
        "unexplained_invisible": len(unexpl_inv),
        "runs": len(runs),
        "longest_run": max(runs) if runs else 0,
        "alphabet": sorted(set(symbols)),
        "alphabet_size": len(set(symbols)),
        "symbol_entropy_bits": round(_entropy(symbols), 3),
        "fraction_inside_words": round(inside_word / len(unexpl_inv), 3) if unexpl_inv else 0.0,
        "fraction_at_boundaries": round(at_boundary / len(unexpl_inv), 3) if unexpl_inv else 0.0,
        "span_fraction_of_text": round(span / max(1, len(text)), 3),
        "count_mod_8": len(unexpl_inv) % 8 if unexpl_inv else None,
    }

    # --- spacing ---------------------------------------------------------
    lines = _LINE_BREAK.split(text)  # CRLF, CR and LF are all line breaks
    trailing_lens: list[int] = []
    trailing_tab_lines = trailing_space_lines = trailing_mixed = 0
    markdown_breaks = ws_only_lines = indented_lines = nonblank = 0
    for raw in lines:
        line = raw[:-1] if raw.endswith("\r") else raw
        if line.strip():
            nonblank += 1
            if line.startswith(("    ", "\t")):
                indented_lines += 1
        elif line:
            ws_only_lines += 1
        m = _TRAIL_RE.search(line)
        if m and line.strip():
            t = m.group(0)
            if t == "  ":
                markdown_breaks += 1
                continue
            trailing_lens.append(len(t))
            has_tab, has_sp = "\t" in t, any(c != "\t" for c in t)
            trailing_tab_lines += has_tab
            trailing_space_lines += has_sp
            trailing_mixed += has_tab and has_sp
    gaps = [(m.start(), len(m.group(1))) for m in _GAP_RE.finditer(text)]
    multi_after_sentence = sum(1 for off, n in gaps if n >= 2 and text[off - 1] in _SENTENCE_END)
    multi_mid_sentence = sum(1 for off, n in gaps if n >= 2 and text[off - 1] not in _SENTENCE_END)
    gap_len_hist = Counter(n for _, n in gaps)
    spacing = {
        "lines": len(lines),
        "nonblank_lines": nonblank,
        "line_endings": ev.line_ending_counts(),
        "lines_with_trailing_whitespace": len(trailing_lens),
        "trailing_lengths_distinct": len(set(trailing_lens)),
        "trailing_with_tabs": trailing_tab_lines,
        "trailing_with_spaces": trailing_space_lines,
        "trailing_mixed_tab_space": trailing_mixed,
        "markdown_hard_breaks": markdown_breaks,
        "whitespace_only_lines": ws_only_lines,
        "looks_like_code": nonblank > 0 and indented_lines / nonblank > 0.3,
        "interword_gaps": len(gaps),
        "multi_space_after_sentence": multi_after_sentence,
        "multi_space_mid_sentence": multi_mid_sentence,
        "gap_length_histogram": {str(k): v for k, v in sorted(gap_len_hist.items())},
    }

    # --- mixed-script words (homoglyph substitution) -------------------
    mixed: list[dict[str, Any]] = []
    for m in _WORD_RE.finditer(text):
        w = m.group(0)
        ss = {script_of(c) for c in w if c.isalpha()} - {None}
        if len(ss & {"latin", "cyrillic", "greek"}) >= 2:
            mixed.append(
                {
                    "offset": m.start(),
                    "word": escape_visible(w),
                    "scripts": sorted(ss),
                    "confusables": [f"U+{ord(c):04X}" for c in w if c in CONFUSABLE_TO_LATIN],
                }
            )

    cat_counts = Counter(s.category for s in specials)
    benign_counts = Counter(s.benign_reason for s in specials if s.benign_reason)
    stats = {
        "bytes": ev.n_bytes,
        "codepoints": ev.n_codepoints,
        "sha256": ev.sha256,
        "encoding": ev.encoding,
        "had_bom": ev.had_bom,
        "words": len(words),
        "letters": letters,
        "emoji_like": emoji,
        "scripts": dict(scripts.most_common()),
        "has_rtl": has_rtl,
        "special_by_category": dict(cat_counts),
        "benign_explanations": dict(benign_counts),
        "unexplained_specials": sum(1 for s in specials if s.benign_reason is None),
    }
    return InspectionReport(
        inspector_version=INSPECTOR_VERSION,
        stats=stats,
        specials=specials,
        spacing=spacing,
        patterns=patterns,
        mixed_script_words=mixed,
    )

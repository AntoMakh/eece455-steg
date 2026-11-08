import pytest

from common.errors import UnsupportedInput
from text_analysis.char_detector import detect_characters
from text_analysis.evidence import TextEvidence, model_view
from text_analysis.inspector import inspect_text

ENGLISH = (
    "The committee met on Tuesday to review the proposal. Members agreed that the budget "
    "should be revised before the next session, and the chair asked for a written summary. "
    "Several questions about the timeline remained open, but the overall plan was accepted."
)


def test_evidence_preserves_bytes_and_invisibles():
    raw = "﻿Hello​ world  \r\n".encode("utf-8")
    ev = TextEvidence.from_bytes(raw)
    assert ev.raw_bytes == raw
    assert ev.text == "﻿Hello​ world  \r\n"  # nothing removed or normalised
    assert ev.had_bom
    assert ev.line_ending_counts() == {"crlf": 1, "lf": 0, "cr": 0}
    assert model_view(ev.text) == "Hello world"  # derived copy only


def test_invalid_utf8_is_rejected_not_replaced():
    with pytest.raises(UnsupportedInput):
        TextEvidence.from_bytes(b"abc\xff\xfedef")


def test_model_view_folds_homoglyphs_only_in_mixed_words():
    assert model_view("pаssword") == "password"  # Cyrillic a inside Latin word
    assert model_view("Москва") == "Москва"  # real Russian kept


@pytest.mark.parametrize(
    "text,reason",
    [
        ("می‌خواهم", "arabic_zwnj_orthography"),  # Persian
        ("I \U0001F469‍\U0001F4BB code", "emoji_zwj_sequence"),
        ("love ❤️ it", "emoji_presentation_selector"),
        ("Il dit : oui", "french_punctuation_spacing"),
        ("about 10 km away", "number_unit_or_digit_grouping"),
        ("ask Dr. Smith", "abbreviation_binding"),
        ("﻿start of file", "byte_order_mark_at_start"),
        ("flag \U0001F3F4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f here", "emoji_subdivision_flag"),
        ("see https://​example.org", "url_or_identifier_break_hint"),
        ("Donau­dampf­schiff­fahrt", "hyphenation_hint_in_long_word"),
    ],
)
def test_benign_contexts_are_explained(text, reason):
    rep = inspect_text(text)
    reasons = {s.benign_reason for s in rep.specials}
    assert reason in reasons, rep.to_dict()


def test_benign_text_is_not_flagged():
    text = ENGLISH + " \U0001F44D\U0001F3FD Il a dit : « bonjour » ! 5 km."
    res = detect_characters(text)
    assert res.decision == "no_evidence", res.to_json()


def test_unexplained_zero_width_block_is_flagged_with_location():
    stego = ENGLISH.replace(" ", " " + "​‌" * 12, 1)
    res = detect_characters(stego)
    assert res.decision == "suspicious"
    kinds = {e.kind for e in res.evidence}
    assert {"unexplained_invisible", "invisible_run", "invisible_small_alphabet"} <= kinds
    first = next(e for e in res.evidence if e.kind == "unexplained_invisible")
    assert first.location["line"] == 1 and "<U+200B>" in first.location["context"]


def test_single_stray_character_is_not_called_a_secret():
    # one ZWSP is "inconclusive" at most: presence alone is not proof
    res = detect_characters(ENGLISH.replace("budget", "bud​get"))
    assert res.decision in ("inconclusive", "no_evidence")
    assert any("not proof" in w for w in res.warnings)


def test_mixed_script_word_is_flagged():
    res = detect_characters(ENGLISH.replace("committee", "cоmmittее").replace("proposal", "prоposal"))
    assert any(e.kind == "mixed_script_word" for e in res.evidence)


def test_markdown_hard_breaks_are_benign():
    text = "First line  \nsecond line  \nthird line\n"
    rep = inspect_text(text)
    assert rep.spacing["markdown_hard_breaks"] == 2
    assert rep.spacing["lines_with_trailing_whitespace"] == 0

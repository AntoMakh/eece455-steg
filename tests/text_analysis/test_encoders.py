import textwrap

import pytest

from common.errors import CapacityExceeded, CorruptPacket, ExtractionFailure, UnsupportedInput
from text_analysis.char_detector import detect_characters
from text_analysis.encoders import (
    FAMILIES,
    SynonymEncoder,
    crc8,
    frame_compact,
    get_encoder,
    load_synonym_pairs,
    split_synonym_pairs,
    unframe_compact,
)

COVER = textwrap.fill(
    "Researchers often find that a large dataset helps them build better models. They tried several "
    "methods and found that the simple approach was important because it was easy to explain to students. "
    "However the main problem was that the old computers were slow, so the team decided to buy new ones "
    "and continue the study during the following year with help from other companies in the region.",
    24,
)


@pytest.mark.parametrize("family", [f for f in FAMILIES if f != "synonym"])
def test_character_families_round_trip_and_are_detected(family):
    enc = get_encoder(family)
    payload = b"\x00\xffok"
    res = enc.encode(COVER, payload)
    assert enc.decode(res.text) == payload
    assert res.payload_bits_net == 32 and res.payload_bits_total == 48
    assert detect_characters(res.text).decision == "suspicious"


@pytest.mark.parametrize("family", [f for f in FAMILIES if f != "synonym"])
def test_cover_does_not_extract(family):
    with pytest.raises((ExtractionFailure, CorruptPacket)):
        get_encoder(family).decode(COVER)


def test_capacity_exceeded_is_typed():
    with pytest.raises(CapacityExceeded):
        get_encoder("interword_spacing").encode("two words", b"too long payload")


def test_ambiguous_cover_is_rejected():
    with pytest.raises(UnsupportedInput):
        get_encoder("zero_width_binary").encode("already​has one", b"x")


def test_corrupted_frame_is_detected():
    bits = frame_compact(b"hello")
    bits[12] ^= 1
    with pytest.raises(CorruptPacket):
        unframe_compact(bits)
    assert crc8(b"123456789") == 0xF4  # CRC-8/SMBUS check value


def test_synonym_round_trip_raw_bits_and_case():
    enc = SynonymEncoder()
    cap = enc.capacity_bits(COVER)
    assert cap >= 10
    bits = [1, 0] * (cap // 2) + [1] * (cap % 2)
    res = enc.encode_bits(COVER, bits)
    assert enc.read_bits(res.text) == bits
    assert detect_characters(res.text).decision == "no_evidence"  # no character-level trace


def test_synonym_article_fix():
    enc = SynonymEncoder([("big", "enormous")])
    assert enc.encode_bits("It was a big dog.", [1]).text == "It was an enormous dog."


def test_synonym_dictionary_is_disjoint_and_splits_deterministically():
    pairs = load_synonym_pairs()
    words = [w for p in pairs for w in p]
    assert len(words) == len(set(words))
    a, b = split_synonym_pairs(pairs)
    assert a and b and not set(a) & set(b)
    assert split_synonym_pairs(pairs) == (a, b)

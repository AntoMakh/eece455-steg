"""Regression tests for defects found by the independent review (v0.1 -> v0.2)."""

import os

import pytest

from common.errors import UnsupportedInput
from text_analysis.analyze import DEFAULT_CONFIG_PATH, analyze_text, combine, load_config
from text_analysis.char_detector import CharDetectorConfig, detect_characters
from text_analysis.cli import main
from text_analysis.encoders import get_encoder
from text_analysis.evidence import TextEvidence

C5 = CharDetectorConfig(threshold=5.0)
PERSIAN = "می‌خواهم کتاب را بخوانم "  # می‌خواهم کتاب را بخوانم
HINDI_OK = "क्‍ष नमस्ते "  # क्‍ष: ZWJ after virama


def zw_bits(n, rng_seed=1):
    import random

    r = random.Random(rng_seed)
    return "".join(r.choice("‌‍") for _ in range(n))


def test_joiner_run_inside_persian_word_is_flagged():
    stego = "می" + zw_bits(64) + "خواهم " + PERSIAN * 5
    assert detect_characters(stego, C5).decision == "suspicious"


def test_spread_joiners_after_right_joining_letters_or_zwj_in_persian_are_flagged():
    # ZWNJ after alef/reh/dal (right-joining) and ZWJ in Persian never occur in real text
    words = ["را‌", "در‍", "خا‌نه", "ام‍روز"]
    assert detect_characters(" ".join(words * 8), C5).decision == "suspicious"


def test_hindi_joiner_without_virama_is_flagged_but_conjunct_is_benign():
    spread = " ".join(["नम‌स्ते", "कि‍ताब"] * 10)
    assert detect_characters(spread, C5).decision == "suspicious"
    assert detect_characters(HINDI_OK * 10, C5).decision == "no_evidence"


def test_real_persian_and_emoji_sequences_stay_benign():
    text = PERSIAN * 10 + " \U0001F3F3️‍\U0001F308 \U0001F3F3️‍⚧️ \U0001F3F4‍☠️ \U0001F9D1\U0001F3FE‍\U0001F52C"
    assert detect_characters(text, C5).decision == "no_evidence"


def test_fake_subdivision_flags_are_flagged_real_ones_are_not():
    fake = "".join("\U0001F3F4" + "".join(chr(0xE0030 + (i + k) % 10) for k in range(6)) + "\U000e007f" for i in range(10))
    assert detect_characters("Plain sentence here. " + fake, C5).decision == "suspicious"
    england = "\U0001F3F4\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"
    assert detect_characters("Go team " + england * 3, C5).decision == "no_evidence"


def test_cr_only_line_endings_do_not_hide_trailing_whitespace():
    cover = open("tests/fixtures/text/cover_plain_en.txt", encoding="utf-8").read()
    stego = get_encoder("trailing_whitespace").encode(cover, b"k").text
    res = detect_characters(stego.replace("\n", "\r"), C5)
    assert res.decision == "suspicious"
    assert any("CR-only" in w for w in res.warnings)
    assert get_encoder("trailing_whitespace").decode(stego.replace("\n", "\r")) == b"k"


def test_default_config_is_the_validated_one_from_any_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("STEG_TEXT_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg = load_config()
    if DEFAULT_CONFIG_PATH.exists():
        assert cfg.config_source == str(DEFAULT_CONFIG_PATH)
        assert cfg.char.threshold != 3.0 or "char_threshold" not in DEFAULT_CONFIG_PATH.read_text()
        assert cfg.linguistic_model_path and os.path.isabs(cfg.linguistic_model_path)


def test_explicit_missing_config_is_a_typed_error(tmp_path, capsys):
    f = tmp_path / "a.txt"
    f.write_text("hello world", encoding="utf-8")
    with pytest.raises(UnsupportedInput):
        load_config(tmp_path / "nope.json")
    assert main(["analyze", str(f), "--config", str(tmp_path / "nope.json")]) == 2
    assert "UnsupportedInput" in capsys.readouterr().err


def test_bad_payload_hex_is_a_typed_error(tmp_path, capsys):
    f = tmp_path / "c.txt"
    f.write_text("one two three four five six seven eight nine ten eleven twelve", encoding="utf-8")
    assert main(["embed", str(f), str(tmp_path / "o.txt"), "--family", "homoglyph", "--payload-hex", "zz"]) == 2
    assert "UnsupportedInput" in capsys.readouterr().err


def test_empty_file_is_not_applicable():
    assert analyze_text(b"").decision == "not_applicable"
    assert analyze_text("﻿".encode()).decision == "not_applicable"


def test_utf16_without_bom_is_rejected_with_a_hint():
    with pytest.raises(UnsupportedInput, match="utf-16"):
        TextEvidence.from_bytes("hello world, plain text".encode("utf-16-le"))
    assert TextEvidence.from_bytes("hello world".encode("utf-16-le"), encoding="utf-16-le").text == "hello world"


def test_linguistic_path_alone_cannot_make_overall_suspicious():
    assert combine("no_evidence", "suspicious") == "inconclusive"
    assert combine("suspicious", "no_evidence") == "suspicious"
    assert combine("inconclusive", "no_evidence") == "inconclusive"
    assert combine("no_evidence", "not_applicable") == "no_evidence"

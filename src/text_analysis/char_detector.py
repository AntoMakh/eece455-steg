"""Character-path detector: turns an InspectionReport into a score + evidence.

Score = sum of log-scaled components for observations that have *no* benign
explanation. Benign observations are listed as evidence with weight 0 so the
reader can see what was considered and dismissed.

The score is an uncalibrated anomaly score. Presence of unusual characters is
evidence of a character-level channel *being possible*, never proof that a
secret message exists. The threshold must be chosen on validation data
(`experiments/text/evaluate.py` writes the chosen value to the model card).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from common.results import DetectionResult, Evidence

from .evidence import TextEvidence
from .inspector import InspectionReport, inspect_text

DETECTOR_ID = "text.char_rules"
DETECTOR_VERSION = "0.1.0"


@dataclass
class CharDetectorConfig:
    threshold: float = 3.0  # default; replace with validation-selected value
    inconclusive_fraction: float = 0.5  # [threshold*f, threshold) -> inconclusive
    min_codepoints_for_confidence: int = 200
    weights: dict[str, float] = field(
        default_factory=lambda: {
            "unexplained_invisible": 2.0,
            "invisible_run": 2.0,
            "invisible_binary_alphabet": 1.5,
            "tag_characters": 3.0,
            "bidi_control": 1.5,
            "unusual_space": 1.5,
            "trailing_whitespace": 1.0,
            "trailing_mixed_tab_space": 2.0,
            "mid_sentence_multi_space": 1.0,
            "mixed_script_word": 2.0,
            "control_char": 1.0,
            "private_use": 0.5,
        }
    )


def _log(n: int) -> float:
    return math.log2(1 + n)


def char_features(report: InspectionReport) -> dict[str, float]:
    """Flat numeric features (also used by the evaluation scripts)."""
    un = report.unexplained
    by = lambda cat: sum(1 for s in un if s.category == cat)  # noqa: E731
    p, sp = report.patterns, report.spacing
    return {
        "unexplained_invisible": p["unexplained_invisible"],
        "longest_invisible_run": p["longest_run"],
        "invisible_alphabet_size": p["alphabet_size"],
        "tag": by("tag"),
        "bidi": by("bidi_control"),
        "unusual_space": by("unusual_space"),
        "control": by("control"),
        "private_use": by("private_use"),
        "kashida_total": report.stats["special_by_category"].get("kashida", 0),
        "trailing_lines": sp["lines_with_trailing_whitespace"],
        "trailing_mixed": sp["trailing_mixed_tab_space"],
        "mid_sentence_multi_space": sp["multi_space_mid_sentence"],
        "interword_gaps": sp["interword_gaps"],
        "mixed_script_words": len(report.mixed_script_words),
        "benign_specials": len(report.specials) - len(un),
        "codepoints": report.stats["codepoints"],
    }


def score_report(report: InspectionReport, cfg: CharDetectorConfig | None = None) -> tuple[float, list[Evidence]]:
    cfg = cfg or CharDetectorConfig()
    w = cfg.weights
    f = char_features(report)
    p, sp = report.patterns, report.spacing
    ev: list[Evidence] = []
    score = 0.0

    def add(kind: str, weight: float, message: str, **loc: Any) -> None:
        nonlocal score
        score += weight
        ev.append(Evidence(kind=kind, message=message, weight=round(weight, 3), location=loc))

    un = report.unexplained
    first = lambda cat: next(({"offset": s.offset, "line": s.line, "col": s.col, "context": s.context} for s in un if s.category == cat), {})  # noqa: E731

    n_inv = f["unexplained_invisible"] - f["tag"]
    if n_inv:
        cps = ", ".join(p["alphabet"][:6])
        add(
            "unexplained_invisible",
            w["unexplained_invisible"] * _log(n_inv),
            f"{n_inv} invisible/format character(s) with no benign context ({cps}).",
            **first("zero_width") or first("variation_selector") or first("filler") or first("soft_hyphen"),
        )
        if p["longest_run"] >= 4:
            add("invisible_run", w["invisible_run"], f"Run of {p['longest_run']} consecutive invisible characters (block insertion pattern).")
        if p["alphabet_size"] in (2, 3, 4) and p["unexplained_invisible"] >= 8:
            add(
                "invisible_small_alphabet",
                w["invisible_binary_alphabet"],
                f"{p['unexplained_invisible']} invisible symbols drawn from an alphabet of {p['alphabet_size']} "
                f"(entropy {p['symbol_entropy_bits']} bits/symbol) -- consistent with binary/quaternary coding.",
            )
    if f["tag"]:
        add("tag_characters", w["tag_characters"] + _log(f["tag"]), f"{f['tag']} Unicode TAG character(s) outside an emoji flag (can carry hidden ASCII).", **first("tag"))
    if f["bidi"]:
        add("bidi_control", w["bidi_control"] * _log(f["bidi"]), f"{f['bidi']} bidirectional control(s) without a benign bidirectional-text context.", **first("bidi_control"))
    if f["unusual_space"]:
        add("unusual_space", w["unusual_space"] * _log(f["unusual_space"]), f"{f['unusual_space']} non-ASCII space(s) between ordinary words.", **first("unusual_space"))
    if f["control"]:
        add("control_char", w["control_char"] * _log(f["control"]), f"{f['control']} C0/C1 control character(s).", **first("control"))
    if f["private_use"]:
        add("private_use", w["private_use"] * _log(f["private_use"]), f"{f['private_use']} private-use code point(s).", **first("private_use"))

    tl = f["trailing_lines"]
    if tl >= 2:
        frac = tl / max(1, sp["nonblank_lines"])
        weight = w["trailing_whitespace"] * _log(tl) * (0.5 if sp["looks_like_code"] else 1.0)
        add("trailing_whitespace", weight, f"{tl} line(s) ({frac:.0%}) end in whitespace, {sp['trailing_lengths_distinct']} distinct lengths.")
        if f["trailing_mixed"] >= 2:
            add("trailing_mixed_tab_space", w["trailing_mixed_tab_space"], f"{f['trailing_mixed']} line endings mix tabs and spaces (SNOW-like pattern).")
    if f["mid_sentence_multi_space"] >= 2:
        add(
            "mid_sentence_multi_space",
            w["mid_sentence_multi_space"] * _log(f["mid_sentence_multi_space"]),
            f"{f['mid_sentence_multi_space']} multi-space gap(s) between words inside sentences "
            f"(of {f['interword_gaps']} gaps).",
        )
    if f["mixed_script_words"]:
        ex = report.mixed_script_words[0]
        add(
            "mixed_script_word",
            w["mixed_script_word"] * _log(f["mixed_script_words"]),
            f"{f['mixed_script_words']} word(s) mix Latin with Cyrillic/Greek look-alikes, e.g. {ex['word']!r}.",
            offset=ex["offset"],
        )

    # Benign context, reported but not scored.
    for reason, n in report.stats["benign_explanations"].items():
        ev.append(Evidence(kind="benign_context", message=f"{n} special character(s) explained as {reason}.", weight=0.0))
    if sp["markdown_hard_breaks"]:
        ev.append(Evidence(kind="benign_context", message=f"{sp['markdown_hard_breaks']} Markdown hard line break(s) (two trailing spaces).", weight=0.0))
    if sp["multi_space_after_sentence"]:
        ev.append(Evidence(kind="benign_context", message=f"{sp['multi_space_after_sentence']} double space(s) after sentence punctuation (typing convention).", weight=0.0))
    return score, ev


def detect_characters(
    ev: TextEvidence | str, cfg: CharDetectorConfig | None = None, report: InspectionReport | None = None
) -> DetectionResult:
    cfg = cfg or CharDetectorConfig()
    if isinstance(ev, str):
        ev = TextEvidence.from_str(ev)
    report = report or inspect_text(ev)
    score, evidence = score_report(report, cfg)

    if score >= cfg.threshold:
        decision = "suspicious"
    elif score >= cfg.threshold * cfg.inconclusive_fraction:
        decision = "inconclusive"
    else:
        decision = "no_evidence"

    warnings = [
        "Character presence is not proof of a hidden message; 'suspicious' means character usage "
        "is consistent with a known insertion channel and lacks a benign explanation.",
    ]
    if report.stats["codepoints"] < cfg.min_codepoints_for_confidence:
        warnings.append(f"Short text ({report.stats['codepoints']} code points): spacing statistics are unreliable.")
    if report.stats["special_by_category"].get("kashida"):
        warnings.append(
            "Arabic kashida present: counted for information only; kashida steganalysis is not enabled "
            "until benign controls and sufficient data are available."
        )
    le = report.spacing["line_endings"]
    if le["cr"] and not le["lf"] and not le["crlf"]:
        warnings.append("CR-only (classic Mac) line endings: lines were split on CR for spacing analysis.")
    if sum(1 for v in le.values() if v) > 1:
        warnings.append(f"Mixed line endings {le}: file may have been edited/converted.")

    return DetectionResult(
        modality="text",
        detector_id=DETECTOR_ID,
        detector_version=DETECTOR_VERSION,
        score=round(score, 4),
        threshold=cfg.threshold,
        decision=decision,
        evidence=evidence,
        warnings=warnings,
        details={"features": char_features(report), "inspection": report.to_dict(max_specials=50)},
    )

"""`analyze_text(raw_text, config) -> DetectionResult` (shared contract, proposal 5.1).

Runs the character path and (if a model is available) the linguistic path,
and reports both separately under `details["paths"]`.

Combined decision (v0.2):
  * the character path is primary: its decision is the overall decision;
  * the linguistic path is ADVISORY: on its own it can raise the overall
    decision to "inconclusive", never to "suspicious", because its measured
    false-positive rate (9.5% in-domain, up to 31% on specialised text) is too
    high to accuse a text by itself.
The overall score is the character-path margin (score - threshold); >= 0 means
the character path exceeded its validation-selected threshold. Not a probability.

Defaults: when no config is passed, `configs/text_analysis.json` (validated
thresholds + model path) is loaded from the repository root, independent of
the current working directory. Override with STEG_TEXT_CONFIG.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from common.errors import UnsupportedInput
from common.results import DetectionResult, Evidence

from .char_detector import CharDetectorConfig, detect_characters
from .evidence import TextEvidence
from .linguistic import LinguisticModel, detect_linguistic

DETECTOR_ID = "text.combined"
DETECTOR_VERSION = "0.2.0"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = REPO_ROOT / "configs" / "text_analysis.json"


@dataclass
class TextAnalysisConfig:
    encoding: str = "utf-8"
    char: CharDetectorConfig = field(default_factory=CharDetectorConfig)
    linguistic_model_path: str | None = None  # None -> linguistic path not applicable
    run_linguistic: bool = True
    config_source: str = "built-in defaults (thresholds NOT validated)"


def load_config(path: str | Path | None = None, encoding: str = "utf-8") -> TextAnalysisConfig:
    """Load validated settings. Relative paths inside the file are resolved
    against the repository root (the config file's grandparent directory).

    An explicitly given path that does not exist raises UnsupportedInput; a
    missing *default* file falls back to built-in defaults with a warning.
    """
    explicit = path is not None or "STEG_TEXT_CONFIG" in os.environ
    p = Path(path) if path is not None else Path(os.environ.get("STEG_TEXT_CONFIG", DEFAULT_CONFIG_PATH))
    cfg = TextAnalysisConfig(encoding=encoding)
    if not p.is_file():
        if explicit:
            raise UnsupportedInput(f"config file not found: {p}")
        return cfg
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UnsupportedInput(f"cannot read config {p}: {exc}") from exc
    root = p.resolve().parent.parent
    if "char_threshold" in data:
        cfg.char = CharDetectorConfig(threshold=float(data["char_threshold"]))
    model = data.get("linguistic_model_path")
    if model:
        mp = Path(model)
        cfg.linguistic_model_path = str(mp if mp.is_absolute() else root / mp)
    cfg.config_source = str(p)
    return cfg


def _load_model(cfg: TextAnalysisConfig) -> tuple[LinguisticModel | None, str | None]:
    if not cfg.run_linguistic:
        return None, "linguistic path disabled by configuration"
    if not cfg.linguistic_model_path:
        return None, "no linguistic model configured"
    path = Path(cfg.linguistic_model_path)
    if not path.exists():
        return None, f"linguistic model not found at {path}; train it with experiments/text/evaluate.py"
    try:
        return LinguisticModel.load(path), None
    except Exception as exc:  # noqa: BLE001 - optional model must not break the char path
        return None, f"could not load linguistic model {path}: {exc}"


def combine(char_decision: str, ling_decision: str) -> str:
    """Overall decision from the two path decisions (see module docstring)."""
    if char_decision == "suspicious":
        return "suspicious"
    if char_decision == "inconclusive" or ling_decision == "suspicious":
        return "inconclusive"
    if char_decision == "not_applicable" and ling_decision in ("not_applicable", "no_evidence"):
        return "not_applicable"
    return "no_evidence"


def analyze_text(raw_text: bytes | str | TextEvidence, config: TextAnalysisConfig | None = None) -> DetectionResult:
    cfg = config or load_config()
    if isinstance(raw_text, TextEvidence):
        ev = raw_text
    elif isinstance(raw_text, bytes):
        ev = TextEvidence.from_bytes(raw_text, encoding=cfg.encoding)
    else:
        ev = TextEvidence.from_str(raw_text)

    input_details = {"sha256": ev.sha256, "bytes": ev.n_bytes, "encoding": ev.encoding, "source": ev.source_path}
    if not ev.text.lstrip("﻿"):
        return DetectionResult(
            modality="text", detector_id=DETECTOR_ID, detector_version=DETECTOR_VERSION, score=0.0, threshold=0.0,
            decision="not_applicable", warnings=["Empty input (no characters after an optional BOM): nothing to analyze."],
            details={"input": input_details, "config_source": cfg.config_source, "paths": {}},
        )

    char_res = detect_characters(ev, cfg.char)
    model, model_warning = _load_model(cfg)
    ling_res = detect_linguistic(ev, model)
    if model_warning:
        ling_res.warnings.append(model_warning)

    decision = combine(char_res.decision, ling_res.decision)
    evidence = [
        Evidence(kind="path:character", message=f"character path (primary): {char_res.decision} "
                 f"(score {char_res.score} vs threshold {char_res.threshold})", weight=round(char_res.score - char_res.threshold, 4)),
        Evidence(kind="path:linguistic", message=f"linguistic path (advisory): {ling_res.decision} "
                 f"(score {ling_res.score} vs threshold {ling_res.threshold})",
                 weight=round(ling_res.score - ling_res.threshold, 4) if ling_res.decision != "not_applicable" else 0.0),
    ]
    warnings = sorted({w for r in (char_res, ling_res) for w in r.warnings})
    if ling_res.decision == "suspicious" and char_res.decision != "suspicious":
        warnings.append("Only the advisory linguistic path fired; overall decision capped at 'inconclusive'.")
    if not cfg.config_source.endswith(".json"):
        warnings.append("Using built-in default thresholds that were not selected on validation data; pass --config.")
    return DetectionResult(
        modality="text",
        detector_id=DETECTOR_ID,
        detector_version=DETECTOR_VERSION,
        score=round(char_res.score - char_res.threshold, 4),
        threshold=0.0,
        decision=decision,
        score_semantics="character-path margin (score - validated threshold); linguistic path is advisory; "
        "uncalibrated, not a probability",
        evidence=evidence,
        warnings=warnings,
        details={"input": input_details, "config_source": cfg.config_source,
                 "paths": {"character": char_res.to_dict(), "linguistic": ling_res.to_dict()}},
    )

"""Common analysis output shared by image and text analysis (proposal 5.1).

A score is NOT a probability unless `calibrated` is True and calibration was
evaluated on suitable held-out data.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Decision = Literal["suspicious", "no_evidence", "inconclusive", "not_applicable"]


@dataclass
class Evidence:
    """One interpretable observation supporting (or weakening) a decision."""

    kind: str  # machine-readable tag, e.g. "zero_width_run"
    message: str  # human-readable explanation
    weight: float = 0.0  # contribution to the score (+ suspicious, - benign)
    location: dict[str, Any] = field(default_factory=dict)  # offsets, lines, ...

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DetectionResult:
    modality: Literal["image", "text"]
    detector_id: str
    detector_version: str
    score: float
    threshold: float
    decision: Decision
    score_semantics: str = "uncalibrated detector score; not a probability"
    calibrated: bool = False
    evidence: list[Evidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence"] = [e.to_dict() for e in self.evidence]
        return d

    def to_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("ensure_ascii", False)
        kwargs.setdefault("indent", 2)
        return json.dumps(self.to_dict(), **kwargs)

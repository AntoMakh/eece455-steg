"""Linguistic baseline: character/word features + logistic regression (or SVM).

Works only on `evidence.model_view(text)`, which strips every character-level
channel (invisible characters, spacing, homoglyphs). The linguistic path is
therefore independent of the character path and the two are reported
separately.

All fitted statistics (TF-IDF vocabulary, word-frequency table, scaler) are
fitted on the training split only. The decision threshold is chosen on the
validation split and stored with the model.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import LinearSVC

from common.results import DetectionResult, Evidence

from .evidence import TextEvidence, model_view

DETECTOR_ID = "text.linguistic_lr"
DETECTOR_VERSION = "0.1.0"
_WORD = re.compile(r"[A-Za-z']+")
MIN_WORDS = 80
LONG_TEXT_WORDS = 800
WINDOW_WORDS = 450
_FUNCTION_WORDS = set(
    "the a an of to in and or but is are was were be been it that this with as for on at by from "
    "not no he she they we you i his her their its our your which who whom what when where why how".split()
)


class StyleFeatures(BaseEstimator, TransformerMixin):
    """Dense stylometric features; word rarity is fitted on training covers.

    Synonym substitution tends to pick rarer words than the author would, so
    mean log-frequency under the training unigram model is a dictionary-
    independent signal (it can transfer to unseen synonym dictionaries).
    """

    def __init__(self, min_count: int = 1):
        self.min_count = min_count

    def fit(self, X: Sequence[str], y: Any = None) -> "StyleFeatures":
        c: Counter[str] = Counter()
        for t in X:
            c.update(w.lower() for w in _WORD.findall(t))
        self.total_ = sum(c.values()) + 1
        self.vocab_ = {w: n for w, n in c.items() if n >= self.min_count}
        return self

    FEATURE_NAMES = ("mean_word_len", "type_token_ratio", "function_word_ratio", "mean_logfreq",
                     "rarest10_logfreq", "oov_rate", "log_len")

    def get_feature_names_out(self, input_features: Any = None) -> np.ndarray:
        return np.asarray(list(self.FEATURE_NAMES), dtype=object)

    def _logp(self, w: str) -> float:
        return math.log((self.vocab_.get(w, 0) + 0.5) / self.total_)

    def transform(self, X: Sequence[str]) -> np.ndarray:
        rows = []
        for t in X:
            ws = [w.lower() for w in _WORD.findall(t)]
            n = max(1, len(ws))
            content = [w for w in ws if w not in _FUNCTION_WORDS] or ["_"]
            lp = sorted(self._logp(w) for w in content)
            k = max(1, len(lp) // 10)
            rows.append(
                [
                    float(np.mean([len(w) for w in ws])) if ws else 0.0,
                    len(set(ws)) / n,  # type-token ratio
                    sum(w in _FUNCTION_WORDS for w in ws) / n,
                    float(np.mean(lp)),
                    float(np.mean(lp[:k])),  # rarest 10% of content words
                    sum(1 for w in content if w not in self.vocab_) / len(content),
                    math.log1p(len(ws)),
                ]
            )
        return np.asarray(rows, dtype=float)


def build_pipeline(classifier: str = "logreg", C: float = 1.0, seed: int = 0) -> Pipeline:
    features = FeatureUnion(
        [
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), min_df=2, max_features=60000, sublinear_tf=True)),
            ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2, max_features=60000, sublinear_tf=True, token_pattern=r"(?u)\b\w+\b")),
            ("style", Pipeline([("f", StyleFeatures()), ("scale", StandardScaler())])),
        ]
    )
    if classifier == "svm":
        clf = LinearSVC(C=C, class_weight="balanced", random_state=seed)
    else:
        clf = LogisticRegression(C=C, class_weight="balanced", max_iter=3000, random_state=seed)
    return Pipeline([("features", features), ("clf", clf)])


def decision_scores(pipe: Pipeline, texts: Sequence[str]) -> np.ndarray:
    views = [model_view(t) for t in texts]
    return np.asarray(pipe.decision_function(views), dtype=float)


@dataclass
class LinguisticModel:
    pipeline: Pipeline
    threshold: float
    language: str = "en"
    trained_on: dict[str, Any] = field(default_factory=dict)  # manifest hash, families, counts
    version: str = DETECTOR_VERSION

    def save(self, path: str | Path) -> None:
        import joblib

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)

    @staticmethod
    def load(path: str | Path) -> "LinguisticModel":
        import joblib

        obj = joblib.load(path)
        if not isinstance(obj, LinguisticModel):
            raise TypeError(f"{path} does not contain a LinguisticModel")
        return obj

    def top_terms(self, view: str, k: int = 6) -> list[tuple[str, float]]:
        """Largest positive contributions (feature value x weight) for one text."""
        clf = self.pipeline.named_steps["clf"]
        feats = self.pipeline.named_steps["features"]
        if not hasattr(clf, "coef_"):
            return []
        x = feats.transform([view])
        coef = clf.coef_.ravel()
        x = x.tocsr() if hasattr(x, "tocsr") else x
        contrib = x.multiply(coef).tocsr() if hasattr(x, "multiply") else x * coef
        names = feats.get_feature_names_out() if hasattr(feats, "get_feature_names_out") else None
        row = contrib.toarray().ravel() if hasattr(contrib, "toarray") else np.asarray(contrib).ravel()
        idx = np.argsort(row)[::-1][:k]
        out = []
        for i in idx:
            if row[i] <= 0:
                break
            out.append((str(names[i]) if names is not None else str(i), round(float(row[i]), 4)))
        return out


def _latin_fraction(view: str) -> float:
    letters = [c for c in view if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if c.isascii()) / len(letters)


def detect_linguistic(ev: TextEvidence | str, model: LinguisticModel | None) -> DetectionResult:
    if isinstance(ev, str):
        ev = TextEvidence.from_str(ev)
    view = model_view(ev.text)
    base = dict(modality="text", detector_id=DETECTOR_ID, detector_version=DETECTOR_VERSION)
    if model is None:
        return DetectionResult(
            **base, score=0.0, threshold=0.0, decision="not_applicable",
            warnings=["No trained linguistic model was supplied; linguistic path skipped."],
        )
    warnings = [
        "Linguistic score reflects word-choice statistics learned from the training families "
        f"({', '.join(model.trained_on.get('families', [])) or 'unknown'}); it does not prove hidden content.",
    ]
    if model.language == "en" and _latin_fraction(view) < 0.8:
        return DetectionResult(
            **{**base, "detector_version": model.version}, score=0.0, threshold=model.threshold, decision="not_applicable",
            warnings=warnings + ["Text is not predominantly Latin-script English; the English model does not apply."],
        )
    n_words = len(_WORD.findall(view))
    if n_words < MIN_WORDS:
        return DetectionResult(
            **{**base, "detector_version": model.version}, score=0.0, threshold=model.threshold, decision="not_applicable",
            warnings=warnings + [f"Short text ({n_words} words): the model was trained on 300-550-word passages and "
                                 f"is not applied below {MIN_WORDS} words."],
        )
    tokens = view.split()
    if len(tokens) > LONG_TEXT_WORDS:
        # The model was trained on 300-550-word passages; length features would
        # extrapolate on long files, so score fixed windows and average them.
        windows = [" ".join(tokens[i : i + WINDOW_WORDS]) for i in range(0, len(tokens), WINDOW_WORDS)]
        windows = [w for w in windows if len(w.split()) >= WINDOW_WORDS // 2] or windows[:1]
        score = float(np.mean(decision_scores(model.pipeline, windows)))
        warnings.append(f"Long text ({len(tokens)} words): score is the mean over {len(windows)} windows of {WINDOW_WORDS} words.")
        view = windows[0]
    else:
        score = float(decision_scores(model.pipeline, [ev.text])[0])
    decision = "suspicious" if score >= model.threshold else "no_evidence"
    evidence = [
        Evidence(kind="linguistic_feature", message=f"term {name!r} pushes toward 'stego'", weight=w)
        for name, w in model.top_terms(view)
    ]
    return DetectionResult(
        **{**base, "detector_version": model.version},
        score=round(score, 4),
        threshold=round(model.threshold, 4),
        decision=decision,
        evidence=evidence,
        warnings=warnings,
        details={"model_view_words": n_words, "trained_on": model.trained_on},
    )

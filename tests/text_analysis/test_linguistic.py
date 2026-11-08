import random

import numpy as np

from text_analysis.encoders import SynonymEncoder
from text_analysis.linguistic import LinguisticModel, build_pipeline, decision_scores, detect_linguistic
from text_analysis.evidence import model_view

BASE = ("The team began the big project and needed help to show the main results. They often tried to "
        "find a quick way to fix each problem, and the important idea was to keep the plan easy. ")


def _corpus(n, seed):
    rng = random.Random(seed)
    filler = "river city museum garden school market history music science village".split()
    covers = [BASE + " ".join(rng.choice(filler) for _ in range(60)) + "." for _ in range(n)]
    enc = SynonymEncoder()
    stegos = [enc.encode_bits(c, [1] * enc.capacity_bits(c)).text for c in covers]
    return covers, stegos


def test_pipeline_separates_obvious_synonym_stego_and_round_trips(tmp_path):
    covers, stegos = _corpus(30, 0)
    X = [model_view(t) for t in covers + stegos]
    y = np.r_[np.zeros(30), np.ones(30)]
    pipe = build_pipeline("logreg", C=1.0).fit(X, y)
    tc, ts = _corpus(10, 1)
    assert decision_scores(pipe, ts).mean() > decision_scores(pipe, tc).mean()

    model = LinguisticModel(pipeline=pipe, threshold=0.0, trained_on={"families": ["synonym"]})
    model.save(tmp_path / "m.joblib")
    loaded = LinguisticModel.load(tmp_path / "m.joblib")
    res = detect_linguistic(ts[0], loaded)
    assert res.decision in ("suspicious", "no_evidence")
    assert res.evidence and res.evidence[0].kind == "linguistic_feature"

    arabic = detect_linguistic("هذا نص عربي " * 30, loaded)
    assert arabic.decision == "not_applicable"


def test_linguistic_ignores_character_channels():
    covers, _ = _corpus(1, 2)
    assert model_view(covers[0].replace(" ", "  ").replace("e", "е")) == model_view(covers[0])

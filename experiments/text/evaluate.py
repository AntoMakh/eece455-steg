"""Train/evaluate both text paths with independent held-out results per family.

    python experiments/text/evaluate.py --manifest data/manifests/text_v1.jsonl --data data/generated/text

Protocol (proposal 7.1 / 7.4):
  * character path: rule weights are fixed a priori; ONE threshold is chosen on
    the validation split (max TPR s.t. FPR <= --max-fpr), then frozen;
  * linguistic path: features + LR fitted on TRAIN covers vs synonym_dictA
    stego; C and threshold chosen on VAL; test is touched once;
  * every family is reported separately on TEST (covers from the same split
    as negatives), plus false-positive rates per benign slice;
  * held-out conditions: synonym_dictB (unseen dictionary), Simple English,
    specialised vocabulary, and non-English Wikipedia are never trained on.

Inference reads only the text files; labels/families come from the manifest
and are used only for scoring.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.metrics import confusion_matrix, roc_auc_score

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from common.manifest import read_manifest, sha256_file  # noqa: E402
from text_analysis.analyze import combine  # noqa: E402
from text_analysis.char_detector import CharDetectorConfig, score_report  # noqa: E402
from text_analysis.evidence import TextEvidence, model_view  # noqa: E402
from text_analysis.inspector import escape_visible, inspect_text  # noqa: E402
from text_analysis.linguistic import LinguisticModel, build_pipeline, decision_scores  # noqa: E402


def wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [float("nan"), float("nan")]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def binary_metrics(neg: np.ndarray, pos: np.ndarray, thr: float) -> dict:
    y = np.r_[np.zeros(len(neg)), np.ones(len(pos))]
    s = np.r_[neg, pos]
    pred = (s >= thr).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    prec = tp / (tp + fp) if tp + fp else float("nan")
    rec = tp / (tp + fn) if tp + fn else float("nan")
    f1 = 2 * prec * rec / (prec + rec) if tp else 0.0
    auc = roc_auc_score(y, s) if len(neg) and len(pos) and len(set(s)) > 1 else float("nan")
    return {
        "n_neg": int(len(neg)), "n_pos": int(len(pos)),
        "roc_auc": round(float(auc), 4), "tpr_recall": round(float(rec), 4), "tpr_ci95": wilson(int(tp), int(tp + fn)),
        "fpr": round(float(fp / (fp + tn)) if fp + tn else float("nan"), 4), "fpr_ci95": wilson(int(fp), int(fp + tn)),
        "precision": round(float(prec), 4), "f1": round(float(f1), 4),
        "confusion": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }


def pick_threshold_fpr(neg: np.ndarray, pos: np.ndarray, max_fpr: float) -> float:
    cands = np.unique(np.r_[neg, pos])
    best_t, best_tpr = float(cands.max()) + 1e-6, -1.0
    for t in cands:
        fpr = float(np.mean(neg >= t)) if len(neg) else 0.0
        tpr = float(np.mean(pos >= t)) if len(pos) else 0.0
        if fpr <= max_fpr and (tpr > best_tpr or (tpr == best_tpr and t > best_t)):
            best_t, best_tpr = float(t), tpr
    return best_t


def pick_threshold_youden(neg: np.ndarray, pos: np.ndarray) -> float:
    cands = np.unique(np.r_[neg, pos])
    j = [np.mean(pos >= t) - np.mean(neg >= t) for t in cands]
    return float(cands[int(np.argmax(j))])


def slice_of(r) -> str:
    return r.slices[1] if len(r.slices) > 1 else r.slices[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="data/manifests/text_v1.jsonl")
    ap.add_argument("--data", default="data/generated/text")
    ap.add_argument("--max-fpr", type=float, default=0.02)
    ap.add_argument("--model-out", default="models/text_linguistic.joblib")
    ap.add_argument("--config-out", default="configs/text_analysis.json")
    ap.add_argument("--results", default="experiments/results/text")
    args = ap.parse_args()

    t0 = time.time()
    recs = list(read_manifest(args.manifest))
    data = Path(args.data)
    texts = {r.sample_id: TextEvidence.from_file(data / r.path).text for r in recs}
    by_id = {r.sample_id: r for r in recs}
    print(f"loaded {len(recs)} samples in {time.time()-t0:.1f}s")

    # ------------------------------------------------------ character path
    cfg = CharDetectorConfig()
    char_score: dict[str, float] = {}
    char_kinds: dict[str, list[str]] = {}
    for r in recs:
        rep = inspect_text(texts[r.sample_id])
        s, ev = score_report(rep, cfg)
        char_score[r.sample_id] = s
        char_kinds[r.sample_id] = [e.kind for e in ev if e.weight > 0]
    print(f"char path scored in {time.time()-t0:.1f}s")

    def scores(pred, ids):
        return np.array([pred[i] for i in ids], dtype=float)

    gen = [r for r in recs if r.slices[0] == "en_general"]
    char_fams = sorted({r.embedding_family for r in gen if r.label == "stego" and not r.embedding_family.startswith("synonym")})
    syn_fams = sorted({r.embedding_family for r in recs if r.embedding_family.startswith("synonym")})

    def ids(split, *, label=None, family=None, slice_=None, general=True, plain=None):
        out = []
        for r in (gen if general else recs):
            if r.split != split or (label and r.label != label) or (family and r.embedding_family != family):
                continue
            if slice_ is not None and slice_of(r) != slice_:
                continue
            if plain is True and len(r.slices) > 1:
                continue
            out.append(r.sample_id)
        return out

    val_neg = ids("val", label="cover")
    val_pos = [i for f in char_fams for i in ids("val", family=f)]
    char_thr = pick_threshold_fpr(scores(char_score, val_neg), scores(char_score, val_pos), args.max_fpr)
    print(f"char threshold (val, FPR<={args.max_fpr}): {char_thr:.3f}")

    test_neg = ids("test", label="cover")
    test_neg_plain = ids("test", label="cover", plain=True)
    char_results = {
        "detector": "text.char_rules", "threshold": round(char_thr, 4),
        "threshold_rule": f"max val TPR subject to val FPR <= {args.max_fpr} (val negatives = plain + benign-template covers)",
        "val": binary_metrics(scores(char_score, val_neg), scores(char_score, val_pos), char_thr),
        "test_by_family": {}, "test_fpr_by_slice": {}, "false_positive_causes": {},
    }
    for fam in char_fams + syn_fams:
        pos = ids("test", family=fam)
        if pos:
            char_results["test_by_family"][fam] = binary_metrics(scores(char_score, test_neg), scores(char_score, pos), char_thr)
    slice_ids: dict[str, list[str]] = defaultdict(list)
    for r in recs:
        if r.split == "test" and r.label == "cover":
            slice_ids[slice_of(r) if len(r.slices) > 1 else r.slices[0]].append(r.sample_id)
    for sl, sids in sorted(slice_ids.items()):
        s = scores(char_score, sids)
        fp = int(np.sum(s >= char_thr))
        char_results["test_fpr_by_slice"][sl] = {"n": len(sids), "fp": fp, "fpr": round(fp / len(sids), 4), "fpr_ci95": wilson(fp, len(sids))}
        causes = Counter(k for i in sids if char_score[i] >= char_thr for k in char_kinds[i])
        if causes:
            char_results["false_positive_causes"][sl] = dict(causes.most_common())

    # ---------------------------------------------------- linguistic path
    def ling_ids(split, fam):
        return ids(split, label="cover", plain=True), ids(split, family=fam)

    tr_neg, tr_pos = ling_ids("train", "synonym_dictA")
    va_neg, va_pos = ling_ids("val", "synonym_dictA")
    Xtr = [texts[i] for i in tr_neg + tr_pos]
    ytr = np.r_[np.zeros(len(tr_neg)), np.ones(len(tr_pos))]
    print(f"linguistic train: {len(tr_neg)} covers / {len(tr_pos)} stego")

    ling_results: dict = {"detector": "text.linguistic_lr", "trained_on": "train covers vs synonym_dictA stego",
                          "model_selection": {}, "test_by_condition": {}, "test_fpr_by_slice": {},
                          "char_families_on_linguistic": {}, "false_positives": []}
    best = None
    for clf in ("logreg", "svm"):
        for C in (0.3, 1.0, 3.0, 10.0):
            pipe = build_pipeline(clf, C=C).fit([model_view(t) for t in Xtr], ytr)
            sv_neg, sv_pos = decision_scores(pipe, [texts[i] for i in va_neg]), decision_scores(pipe, [texts[i] for i in va_pos])
            auc = roc_auc_score(np.r_[np.zeros(len(sv_neg)), np.ones(len(sv_pos))], np.r_[sv_neg, sv_pos])
            ling_results["model_selection"][f"{clf}_C{C}"] = round(float(auc), 4)
            print(f"  {clf} C={C}: val AUC {auc:.4f}")
            if clf == "logreg" and (best is None or auc > best[0]):  # LR is the reported baseline
                best = (auc, C, pipe, sv_neg, sv_pos)
    _, C, pipe, sv_neg, sv_pos = best
    ling_thr = pick_threshold_youden(sv_neg, sv_pos)
    ling_results.update({"classifier": "logreg", "C": C, "threshold": round(ling_thr, 4), "threshold_rule": "Youden J on val"})
    ling_results["val"] = binary_metrics(sv_neg, sv_pos, ling_thr)

    all_ling = {}
    eval_ids = [r.sample_id for r in recs if r.split == "test" and r.language == "en"]
    for i, s in zip(eval_ids, decision_scores(pipe, [texts[i] for i in eval_ids])):
        all_ling[i] = float(s)

    te_neg = ids("test", label="cover", plain=True)
    for name, fam, sl in [("familiar_dictA", "synonym_dictA", "en_general"), ("heldout_dictB", "synonym_dictB", "en_general"),
                          ("specialized_dictA", "synonym_dictA", "en_specialized"), ("simple_english_dictA", "synonym_dictA", "en_simple")]:
        neg = [r.sample_id for r in recs if r.split == "test" and r.label == "cover" and r.slices == [sl]]
        pos = [r.sample_id for r in recs if r.split == "test" and r.embedding_family == fam and r.slices[0] == sl]
        if neg and pos:
            ling_results["test_by_condition"][name] = binary_metrics(scores(all_ling, neg), scores(all_ling, pos), ling_thr)
    ling_results["tpr_by_changed_words"] = {}
    for fam in syn_fams:
        rows = {}
        for lo, hi in [(1, 3), (4, 6), (7, 10), (11, 15), (16, 10**6)]:
            pos = [r.sample_id for r in gen if r.split == "test" and r.embedding_family == fam and lo <= r.changed_units <= hi]
            if pos:
                k = int(np.sum(scores(all_ling, pos) >= ling_thr))
                rows[f"{lo}-{hi if hi < 10**6 else 'max'}"] = {"n": len(pos), "tpr": round(k / len(pos), 4), "tpr_ci95": wilson(k, len(pos))}
        ling_results["tpr_by_changed_words"][fam] = rows
    for fam in char_fams:
        pos = ids("test", family=fam)
        ling_results["char_families_on_linguistic"][fam] = binary_metrics(scores(all_ling, te_neg), scores(all_ling, pos), ling_thr)
    for sl, sids in sorted(slice_ids.items()):
        en = [i for i in sids if i in all_ling]
        if not en:
            ling_results["test_fpr_by_slice"][sl] = {"n": len(sids), "note": "not English: linguistic model not applicable"}
            continue
        s = scores(all_ling, en)
        fp = int(np.sum(s >= ling_thr))
        ling_results["test_fpr_by_slice"][sl] = {"n": len(en), "fp": fp, "fpr": round(fp / len(en), 4), "fpr_ci95": wilson(fp, len(en))}

    model = LinguisticModel(pipeline=pipe, threshold=ling_thr, language="en", trained_on={
        "manifest": Path(args.manifest).name, "manifest_sha256": sha256_file(args.manifest),
        "families": ["synonym_dictA"], "n_train": len(Xtr), "C": C,
    })
    fp_ids = sorted((i for i in all_ling if by_id[i].label == "cover" and all_ling[i] >= ling_thr and len(by_id[i].slices) == 1),
                    key=lambda i: -all_ling[i])[:8]
    for i in fp_ids:
        r = by_id[i]
        ling_results["false_positives"].append({
            "sample_id": i, "slice": r.slices[0], "score": round(all_ling[i], 3), "source": r.source,
            "top_terms": model.top_terms(model_view(texts[i]), k=5), "excerpt": escape_visible(texts[i][:160]),
        })

    model.save(args.model_out)
    Path(args.config_out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.config_out).write_text(json.dumps({
        "char_threshold": round(char_thr, 4), "linguistic_model_path": args.model_out,
        "selected_on": "validation split of " + Path(args.manifest).name, "manifest_sha256": sha256_file(args.manifest),
    }, indent=2) + "\n", encoding="utf-8")

    # ------------------------------------------------ combined decision
    # Same rule as text_analysis.analyze.combine: character path primary,
    # linguistic advisory (can only raise to "inconclusive").
    def overall(i: str) -> str:
        cs = char_score[i]
        cd = "suspicious" if cs >= char_thr else ("inconclusive" if cs >= char_thr * cfg.inconclusive_fraction else "no_evidence")
        ld = "not_applicable" if i not in all_ling else ("suspicious" if all_ling[i] >= ling_thr else "no_evidence")
        return combine(cd, ld)

    def rates(sids: list[str]) -> dict:
        d = Counter(overall(i) for i in sids)
        n = len(sids)
        s, f = d["suspicious"], d["suspicious"] + d["inconclusive"]
        return {"n": n, "suspicious": round(s / n, 4), "suspicious_ci95": wilson(s, n),
                "suspicious_or_inconclusive": round(f / n, 4), "flagged_ci95": wilson(f, n)}

    combined = {"rule": "character primary; linguistic advisory (raises to inconclusive only)",
                "stego_by_family": {}, "benign_by_slice": {}}
    for fam in char_fams + syn_fams:
        pos = ids("test", family=fam)
        if pos:
            combined["stego_by_family"][fam] = rates(pos)
    for sl, sids in sorted(slice_ids.items()):
        combined["benign_by_slice"][sl] = rates(sids)
    combined["benign_all_english_test"] = rates(test_neg)

    split_counts = Counter((r.split, r.label) for r in recs)
    results = {
        "manifest": args.manifest, "manifest_sha256": sha256_file(args.manifest), "n_samples": len(recs),
        "counts": {f"{s}/{l}": n for (s, l), n in sorted(split_counts.items())},
        "character_path": char_results, "linguistic_path": ling_results, "combined_decision": combined,
        "runtime_s": round(time.time() - t0, 1),
    }
    out = Path(args.results)
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"char_test": {k: (v["roc_auc"], v["tpr_recall"], v["fpr"]) for k, v in char_results["test_by_family"].items()},
                      "char_slice_fpr": {k: v["fpr"] for k, v in char_results["test_fpr_by_slice"].items()},
                      "ling_test": {k: (v["roc_auc"], v["tpr_recall"], v["fpr"]) for k, v in ling_results["test_by_condition"].items()},
                      "ling_slice_fpr": {k: v.get("fpr") for k, v in ling_results["test_fpr_by_slice"].items()}}, indent=1))
    print(f"done in {time.time()-t0:.1f}s -> {out/'metrics.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

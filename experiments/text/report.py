"""Render experiments/results/text/metrics.json as markdown tables.

    python experiments/text/report.py > docs/text_analysis_results_tables.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def ci(c: list) -> str:
    return f"[{c[0]:.2f}, {c[1]:.2f}]" if c and c[0] == c[0] else "–"


def fam_table(rows: dict) -> list[str]:
    out = ["| Family | n cover / stego | ROC-AUC | TPR (95% CI) | FPR (95% CI) | Precision | F1 |", "|---|---|---|---|---|---|---|"]
    for fam, m in rows.items():
        out.append(f"| `{fam}` | {m['n_neg']} / {m['n_pos']} | {m['roc_auc']:.3f} | {m['tpr_recall']:.3f} {ci(m['tpr_ci95'])} | "
                   f"{m['fpr']:.3f} {ci(m['fpr_ci95'])} | {m['precision']:.3f} | {m['f1']:.3f} |")
    return out


def slice_table(rows: dict) -> list[str]:
    out = ["| Benign slice (test) | n | False positives | FPR (95% CI) |", "|---|---|---|---|"]
    for sl, m in rows.items():
        if "fpr" not in m:
            out.append(f"| `{sl}` | {m['n']} | – | {m.get('note', '')} |")
        else:
            out.append(f"| `{sl}` | {m['n']} | {m['fp']} | {m['fpr']:.3f} {ci(m['fpr_ci95'])} |")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--metrics", default="experiments/results/text/metrics.json")
    args = ap.parse_args()
    m = json.loads(Path(args.metrics).read_text(encoding="utf-8"))
    c, l = m["character_path"], m["linguistic_path"]
    lines = [f"Generated from `{args.metrics}` (manifest sha256 `{m['manifest_sha256'][:12]}…`, {m['n_samples']} samples).", ""]
    lines += ["### Character path — test split, per family", "",
              f"Threshold **{c['threshold']}** ({c['threshold_rule']}).", ""] + fam_table(c["test_by_family"])
    lines += ["", "### Character path — false positives on benign test slices", ""] + slice_table(c["test_fpr_by_slice"])
    if c["false_positive_causes"]:
        lines += ["", "Evidence kinds behind character-path false positives:", ""]
        for sl, causes in c["false_positive_causes"].items():
            lines.append(f"* `{sl}`: " + ", ".join(f"{k} ×{v}" for k, v in causes.items()))
    lines += ["", "### Linguistic path — test split, per condition", "",
              f"Logistic regression, C={l['C']}, threshold **{l['threshold']}** ({l['threshold_rule']}); trained on {l['trained_on']}.", ""]
    lines += fam_table(l["test_by_condition"])
    lines += ["", "Model selection (validation ROC-AUC): " + ", ".join(f"{k} {v:.3f}" for k, v in l["model_selection"].items())]
    lines += ["", "### Linguistic path — TPR by number of substituted words (test, en_general)", "",
              "| Family | changed words | n | TPR (95% CI) |", "|---|---|---|---|"]
    for fam, rows in l["tpr_by_changed_words"].items():
        for b, r in rows.items():
            lines.append(f"| `{fam}` | {b} | {r['n']} | {r['tpr']:.3f} {ci(r['tpr_ci95'])} |")
    lines += ["", "### Linguistic path — false positives on benign test slices", ""] + slice_table(l["test_fpr_by_slice"])
    lines += ["", "### Linguistic path on character families (path independence check)", ""] + fam_table(l["char_families_on_linguistic"])
    comb = m.get("combined_decision")
    if comb:
        lines += ["", f"### Combined decision ({comb['rule']}) — test", "",
                  "| Samples | n | Overall suspicious (95% CI) | Suspicious or inconclusive (95% CI) |", "|---|---|---|---|"]
        rows = [("all English benign", comb["benign_all_english_test"])]
        rows += [(f"benign `{k}`", v) for k, v in comb["benign_by_slice"].items()]
        rows += [(f"stego `{k}`", v) for k, v in comb["stego_by_family"].items()]
        for name, r in rows:
            lines.append(f"| {name} | {r['n']} | {r['suspicious']:.3f} {ci(r['suspicious_ci95'])} | "
                         f"{r['suspicious_or_inconclusive']:.3f} {ci(r['flagged_ci95'])} |")
    if l["false_positives"]:
        lines += ["", "### Highest-scoring linguistic false positives (plain covers)", "", "| Slice | Score | Top terms | Source |", "|---|---|---|---|"]
        for fp in l["false_positives"]:
            terms = ", ".join(f"`{t}`" for t, _ in fp["top_terms"][:4])
            lines.append(f"| `{fp['slice']}` | {fp['score']} | {terms} | {fp['source']} |")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Text steganalysis (`src/text_analysis/`)

Owner: Karen · Branch: `feature/text-analysis` · Reviewer: Antonio

Analyzes a raw text file through two independent paths and reports them separately. Results: [text_analysis_results.md](text_analysis_results.md). Data format and split rules: [data_specification.md](data_specification.md).

## Quick start

```bash
pip install -e .[dev]                       # or: set PYTHONPATH=src
python -m text_analysis analyze tests/fixtures/text/stego_zero_width.txt
python -m text_analysis analyze FILE --json            # loads configs/text_analysis.json automatically
python -m pytest
```

`analyze` prints an overall decision, the decision of each path with its score and threshold, the evidence (with line, column and an escaped context such as `river<U+200B><U+200C>…`), and applicability warnings. A missing linguistic model does not stop the character path from running.

## Design

| Module | Role |
|---|---|
| `evidence.py` | Reads the file's bytes and decodes them with an explicit, strict encoding. The evidence copy keeps the BOM, CR/LF, invisible characters and unusual spaces. `model_view()` is a separate, normalised copy used only by the linguistic model. |
| `inspector.py` | Lists facts only: code points, scripts, emoji, every special character with its offset and context, spacing statistics, insertion patterns (runs, alphabet size, entropy, position) and mixed-script words. It checks each special character against benign contexts: Persian/Indic ZWNJ and ZWJ, emoji ZWJ sequences, VS16 and keycaps, subdivision flags, French narrow-NBSP typography, number grouping, `Dr. Smith`, URL break hints, soft hyphens in long words, a BOM at offset 0, directional marks in RTL text, Markdown hard breaks, and a double space after a sentence. |
| `char_detector.py` | **Flags.** Adds log-scaled weights for the observations that have no benign explanation. Benign observations are listed with weight 0. |
| `encoders.py` | **Extracts.** Encoders and decoders for known rules, used as controlled data generators. The detectors never call them. |
| `linguistic.py` | Character 2–4-gram and word 1–2-gram TF-IDF features plus stylometric word-rarity features, classified with logistic regression (an SVM is compared). It runs only on the model view, so it ignores every character-level channel. |
| `analyze.py` | The shared `analyze_text(raw_text, config) -> DetectionResult` contract. The character path is primary; the linguistic path is advisory and can only raise the overall decision to "inconclusive". The overall score is the character-path margin (score − threshold). With no config it loads the validated `configs/text_analysis.json` from the repo root, whatever the working directory. |
| `cli.py` | `analyze`, `inspect`, `embed` (generator) and `extract` (known rule). |

### Text families (controlled generators)

| Family | Rule | Framing |
|---|---|---|
| `zero_width_binary` / `_quaternary` | ZWSP/ZWNJ (+ZWJ/WJ) block inserted after the first word | len8 + payload + CRC-8 |
| `zero_width_binary_spread` | one ZW symbol per word gap | same |
| `unicode_tags` | hex nibbles as invisible TAG characters ("ASCII smuggling") | same |
| `trailing_whitespace` | 3 bits per line: space = 0, tab = 1 (SNOW-like) | same |
| `interword_spacing` | single or double space between words | same |
| `unicode_space` | ASCII space or NO-BREAK SPACE | same |
| `homoglyph` | Latin letter or its Cyrillic look-alike | same |
| `synonym_dictA` / `synonym_dictB` | naive synonym-pair substitution (389 pairs, deterministically hash-split 187 A / 202 B); fills every slot | raw bits |

### Interpretation rules

* **Character presence is not proof of a secret.** A single stray ZWSP scores 2.0, below the validated threshold of 5.0 and its inconclusive band (2.5), so it gives "no_evidence" and never "suspicious". "Suspicious" means character usage matches a known insertion channel and has no benign explanation. Recovering a payload is a separate `extract` call for a specific, known rule.
* Scores are uncalibrated (`calibrated: false`). Thresholds were chosen on the validation split and are stored in `configs/text_analysis.json`, which `analyze` loads by default. An explicit `--config` that does not exist is an error.
* An overall "inconclusive" is common on benign text (16% of English test texts, mostly from the advisory linguistic path). Only "suspicious" carries the ~1.3% validated false-positive rate.
* Edge cases: an empty file is `not_applicable`; a file that decodes to many NULs (UTF-16 without a BOM) is rejected with an encoding hint; CR-only line endings are supported with a warning; files over 800 words are scored by the linguistic model in 450-word windows.
* Arabic kashida is counted and reported as a warning but not scored. It needs benign controls and enough data before it becomes a family (proposal item 6).
* The linguistic model was trained on English Wikipedia. It returns `not_applicable` for text that is not mostly Latin script or is under 80 words (every evaluated passage is 300–550 words, so this changes no reported metric).

## Reproducing the experiment

```bash
python experiments/text/fetch_corpus.py --out data/raw/text           # frozen 2023-11-01 Wikipedia dump (CC BY-SA)
python experiments/text/build_dataset.py                              # covers, stego, benign controls, manifest
python experiments/text/evaluate.py                                   # metrics.json, model, thresholds
```

**What is in the repository:** the raw corpus (`data/raw/text/`), all generated samples (`data/generated/text/`), the trained linguistic model (`models/text_linguistic.joblib`), the gzipped manifest (`data/manifests/text_v1.jsonl.gz`, read directly by `read_manifest`), the article source list, `configs/text_analysis.json` and the metrics. Teammates can run `analyze` and `evaluate.py` straight after cloning, without rebuilding. These files are marked byte-exact in `.gitattributes`, so line endings are never converted and the manifest hashes stay valid. This is a team decision that departs from proposal §5.3 for the text data only. The corpus is Wikipedia text under CC BY-SA 4.0, so keep attribution if it is shared outside the team.

**What is not:** the hidden payloads (`data/private/text_payloads.private.jsonl`). They are the secret ground truth and stay local; rebuild them with `build_dataset.py` if needed.

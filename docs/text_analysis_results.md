# Text steganalysis — baseline results (v0.2)

> **v0.2 (after independent review).** An adversarial review found evasions and contract gaps; all were reproduced and fixed:
> * runs of joiners inside Persian or Hindi words, and spread joiners in invalid positions, were explained as normal spelling — now no invisible character next to another invisible character gets a benign explanation; Hindi ZWJ/ZWNJ is benign only next to a virama; Persian ZWNJ only after a left-joining letter (all 2,613 corpus ZWNJs and all 184 Hindi joiners satisfy this; ZWJ never occurs in fa/ar text);
> * fake emoji subdivision flags could carry TAG characters — only the three RGI flags (England, Scotland, Wales) are now benign;
> * CR-only line endings hid trailing-whitespace stego — CR, CRLF and LF are now all line breaks, and CR-only files get a warning;
> * the overall decision let the weak linguistic path accuse a text by itself — it is now advisory (can only raise the overall decision to "inconclusive"), and the combined decision is measured below;
> * the CLI default was an unvalidated threshold and a cwd-relative model path — the validated `configs/text_analysis.json` is now loaded from the repo root by default.
>
> Re-running the evaluation with the v0.2 rules changed **no** test number for any family or benign slice. Note that these rule changes were made after the v0.1 test set had been seen (they target adversarial inputs, not test false positives); a fresh held-out set is needed for a fully clean v0.2 estimate. v0.1 metrics are kept locally for comparison.

Full tables (generated from `experiments/results/text/metrics.json`): [text_analysis_results_tables.md](text_analysis_results_tables.md).
Reproduce: see [text_analysis.md](text_analysis.md#reproducing-the-experiment).

## Data

* **Corpus:** 829 unique Wikipedia articles (CC BY-SA). Most come from the frozen 2023-11-01 dump: 360 English and 80 Simple English. The 39 specialised articles (medical, legal, technical, finance) are current revisions fetched via the MediaWiki API. *Pharmacokinetics* appears twice in the source list (dump + live), but its file was overwritten and it was used once. 350 non-English articles cover fa, ar, hi, fr, de, ru, ja and th.
* **Samples:** 1,118 passages in 722 source groups, giving 12,433 samples. English passages are 300–550 words, wrapped at 76 columns.
* **Splits:** 70/15/15 by salted hash of the source group, assigned before any variant was made. Simple English, specialised and non-English slices are *held-out conditions*: they are in test only and never trained on.
* **Per general-English (`en_general`) passage** (Simple English and specialised passages get only a cover and a dictionary-A synonym stego; non-English passages are covers only): 1 cover, 8 character-family stegos (payload 1–16 bytes, compact framing), 2 synonym stegos (dictionary halves A and B, every slot filled), and 12 benign template variants. The variants keep the cover label and add emoji ZWJ sequences, Markdown hard breaks, French typography, NBSP units, soft hyphens, bidi marks, BOM+CRLF, a double space after sentences, code with trailing whitespace, HTML `&nbsp;`, URL ZWSP and Cyrillic quotes.

## Character path (rule-based; threshold 5.0 chosen on validation for FPR ≤ 2%)

| Family | Test ROC-AUC | TPR | FPR* |
|---|---|---|---|
| zero-width (binary, quaternary, spread), Unicode tags | 1.000 | 1.00 | 0.013 |
| trailing whitespace | 0.995 | 0.98 | 0.013 |
| homoglyph | 0.995 | 0.93 | 0.013 |
| unicode_space (NBSP) | 0.997 | 0.91 | 0.013 |
| interword_spacing | 0.957 | **0.42** | 0.013 |
| synonym (A, B) | 0.42 | 0.00 | 0.013 |

\*FPR on 1,092 English test negatives (plain covers plus all benign templates).

* Invisible-character families are trivially separable at these payloads. This shows that inserting invisible characters leaves a strong trace. It does **not** show that any flagged text contains a secret.
* **Interword spacing** is the weak family. Double spaces carry little evidence per change, and the threshold is pushed up by the benign HTML-`&nbsp;` slice.
* As expected, the character path sees nothing in synonym stego. This is why a separate linguistic path exists.

### False positives (character path)

| Benign slice | FPR | Cause (inspected manually) |
|---|---|---|
| HTML `&nbsp;` copy-paste | **0.167** | NBSP between ordinary words cannot be told apart from the `unicode_space` channel. This is an inherent ambiguity, not a bug. |
| Specialised (maths/science) | 0.051 | Wikipedia maths markup: U+2061 FUNCTION APPLICATION after `log`, U+2060 WORD JOINER around variables, and Greek variables next to Latin (`2πi`, `λI`, `ΓD`) read as mixed-script words. |
| Arabic | 0.012 | Tatweel in the Hijri-year abbreviation `هـ` and ZWNJ outside letter–letter context. |
| Hindi | 0.018 | Runs of NBSP used to indent poetry. |
| Russian | 0.015 | Soft hyphens marking syllables in short words (`Да­та`). |
| Persian ZWNJ, emoji, French typography, bidi marks, BOM/CRLF, Markdown, code, URL ZWSP, de/fr/ja/th | 0.000 | Explained by the benign-context rules. |

**Caveat on the template slices:** each benign template inserts the same fixed strings (e.g. the same French sentence, the same emoji list) in every split, so the validation threshold has already "seen" them. Their 0.000 rates show the rules handle these specific phenomena; they are not independent evidence about unseen benign formatting. Randomised or naturally occurring benign samples are needed for that.

**v0.2 rule candidates** (not applied, because they were found on test-only slices and need fresh held-out data to evaluate): mathematical-notation context for U+2061/U+2060 and Greek symbols; `هـ` abbreviation; NBSP indentation runs; soft hyphens in any word of a soft-hyphenated text.

## Linguistic path (LR on char/word TF-IDF + rarity features; trained on dictionary A)

| Condition (test) | ROC-AUC | TPR | FPR |
|---|---|---|---|
| Familiar dictionary A | **0.847** | 0.64 | 0.095 |
| **Held-out dictionary B** | **0.592** | 0.13 | 0.095 |
| Specialised vocabulary, dict A | 0.740 | 0.69 | **0.308** |
| Simple English, dict A | 0.716 | 0.45 | **0.185** |
| Character families (independence check) | 0.50 | ≈FPR | — |

* **Detection grows with the number of substitutions** (dict A): TPR 0.29 for 1–3 changed words, 0.70 for 4–6 and 0.94 for 7–10.
* **It does not transfer to an unseen dictionary.** The model mostly learns *which words* the known tool uses. On dict B, TPR falls as the number of substitutions grows. The dictionary-independent rarity features are not enough at this data size.
* **Language variation and specialised vocabulary are the main false-positive sources.** Clean specialised articles are flagged at 31% and Simple English at 19%, against 9.5% for in-domain covers. The top contributing features are rarity, word length and type-token ratio, which rise naturally in technical prose and fall in simplified prose. The highest-scoring false positives include *Superconductivity*, *Pharmacokinetics*, *Glomerulonephritis* and *Collateralized debt obligation*.
* **Translation** could not be tested: no translated-English source has been collected yet (open item).
* Model selection: LR's best C (10) was at the edge of the grid, and a linear SVM reached a higher validation AUC (0.807 vs 0.772). LR is reported because it was the pre-declared baseline.
* The language gate returns `not_applicable` for every non-English slice, so the English model never scores Persian or Arabic text.

## Combined decision (what `analyze` actually outputs; test split)

The character path decides; the linguistic path is advisory and can only raise the overall decision to "inconclusive".

| Test samples | n | Overall "suspicious" | "Suspicious" or "inconclusive" |
|---|---|---|---|
| All English benign (plain + templates) | 1,092 | **0.013** [0.01, 0.02] | 0.164 [0.14, 0.19] |
| Specialised articles (benign) | 78 | 0.051 | 0.359 |
| Simple English (benign) | 65 | 0.000 | 0.200 |
| HTML `&nbsp;` (benign) | 84 | 0.167 | 1.000 |
| Character families (stego) | 79–84 each | 0.42–1.00 | 0.99–1.00 |
| Synonym dict A / B (stego) | 70 / 67 | 0.000 | 0.643 / 0.134 |

So an overall "suspicious" carries the character path's ~1.3% false-positive rate, while "inconclusive" is common on benign text (16%, and 36% on specialised prose) and should be read as "worth a look", not as evidence of hiding.

## What these results do and do not support

* Character-level channels in this generator family are easy to *flag*. The open problem is benign look-alikes (HTML NBSP, maths markup), not detection power.
* Synonym substitution is detectable only for a known dictionary with several substitutions per passage. Claims about unknown synonym tools are not supported.
* Scores are uncalibrated. Test sets are small (15–84 negatives per slice; Japanese and Thai have only 15), so see the 95% Wilson intervals in the tables.
* Arabic kashida/diacritics are not scored. The Hijri `هـ` finding shows why benign controls must come first.

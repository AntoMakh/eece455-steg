Generated from `experiments/results/text/metrics.json` (manifest sha256 `1ee67f4c284a…`, 12433 samples).

### Character path — test split, per family

Threshold **5.0** (max val TPR subject to val FPR <= 0.02 (val negatives = plain + benign-template covers)).

| Family | n cover / stego | ROC-AUC | TPR (95% CI) | FPR (95% CI) | Precision | F1 |
|---|---|---|---|---|---|---|
| `homoglyph` | 1092 / 82 | 0.995 | 0.927 [0.85, 0.97] | 0.013 [0.01, 0.02] | 0.844 | 0.884 |
| `interword_spacing` | 1092 / 84 | 0.957 | 0.417 [0.32, 0.52] | 0.013 [0.01, 0.02] | 0.714 | 0.526 |
| `trailing_whitespace` | 1092 / 84 | 0.995 | 0.976 [0.92, 0.99] | 0.013 [0.01, 0.02] | 0.854 | 0.911 |
| `unicode_space` | 1092 / 79 | 0.997 | 0.911 [0.83, 0.96] | 0.013 [0.01, 0.02] | 0.837 | 0.873 |
| `unicode_tags` | 1092 / 84 | 1.000 | 1.000 [0.96, 1.00] | 0.013 [0.01, 0.02] | 0.857 | 0.923 |
| `zero_width_binary` | 1092 / 84 | 1.000 | 1.000 [0.96, 1.00] | 0.013 [0.01, 0.02] | 0.857 | 0.923 |
| `zero_width_binary_spread` | 1092 / 84 | 1.000 | 1.000 [0.96, 1.00] | 0.013 [0.01, 0.02] | 0.857 | 0.923 |
| `zero_width_quaternary` | 1092 / 84 | 1.000 | 1.000 [0.96, 1.00] | 0.013 [0.01, 0.02] | 0.857 | 0.923 |
| `synonym_dictA` | 1092 / 70 | 0.424 | 0.000 [0.00, 0.05] | 0.013 [0.01, 0.02] | 0.000 | 0.000 |
| `synonym_dictB` | 1092 / 67 | 0.424 | 0.000 [0.00, 0.05] | 0.013 [0.01, 0.02] | 0.000 | 0.000 |

### Character path — false positives on benign test slices

| Benign slice (test) | n | False positives | FPR (95% CI) |
|---|---|---|---|
| `ar` | 83 | 1 | 0.012 [0.00, 0.07] |
| `benign_bidi_mixed` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_bom_crlf` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_code_trailing` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_cyrillic_quote` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_emoji` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_french_typography` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_html_nbsp` | 84 | 14 | 0.167 [0.10, 0.26] |
| `benign_markdown` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_nbsp_units` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_sentence_double_space` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_soft_hyphen` | 84 | 0 | 0.000 [0.00, 0.04] |
| `benign_zwsp_url` | 84 | 0 | 0.000 [0.00, 0.04] |
| `de` | 61 | 0 | 0.000 [0.00, 0.06] |
| `en_general` | 84 | 0 | 0.000 [0.00, 0.04] |
| `en_simple` | 65 | 0 | 0.000 [0.00, 0.06] |
| `en_specialized` | 78 | 4 | 0.051 [0.02, 0.12] |
| `fa` | 81 | 0 | 0.000 [0.00, 0.05] |
| `fr` | 80 | 0 | 0.000 [0.00, 0.05] |
| `hi` | 54 | 1 | 0.018 [0.00, 0.10] |
| `ja` | 15 | 0 | 0.000 [0.00, 0.20] |
| `ru` | 68 | 1 | 0.015 [0.00, 0.08] |
| `th` | 15 | 0 | 0.000 [0.00, 0.20] |

Evidence kinds behind character-path false positives:

* `ar`: unexplained_invisible ×1
* `benign_html_nbsp`: unusual_space ×14
* `en_specialized`: mixed_script_word ×4, unexplained_invisible ×3
* `hi`: unusual_space ×1
* `ru`: unexplained_invisible ×1, unusual_space ×1

### Linguistic path — test split, per condition

Logistic regression, C=10.0, threshold **-4.6544** (Youden J on val); trained on train covers vs synonym_dictA stego.

| Family | n cover / stego | ROC-AUC | TPR (95% CI) | FPR (95% CI) | Precision | F1 |
|---|---|---|---|---|---|---|
| `familiar_dictA` | 84 / 70 | 0.847 | 0.643 [0.53, 0.74] | 0.095 [0.05, 0.18] | 0.849 | 0.732 |
| `heldout_dictB` | 84 / 67 | 0.592 | 0.134 [0.07, 0.24] | 0.095 [0.05, 0.18] | 0.529 | 0.214 |
| `specialized_dictA` | 78 / 70 | 0.740 | 0.686 [0.57, 0.78] | 0.308 [0.22, 0.42] | 0.667 | 0.676 |
| `simple_english_dictA` | 65 / 49 | 0.716 | 0.449 [0.32, 0.59] | 0.185 [0.11, 0.30] | 0.647 | 0.530 |

Model selection (validation ROC-AUC): logreg_C0.3 0.591, logreg_C1.0 0.660, logreg_C3.0 0.725, logreg_C10.0 0.772, svm_C0.3 0.726, svm_C1.0 0.783, svm_C3.0 0.800, svm_C10.0 0.807

### Linguistic path — TPR by number of substituted words (test, en_general)

| Family | changed words | n | TPR (95% CI) |
|---|---|---|---|
| `synonym_dictA` | 1-3 | 21 | 0.286 [0.14, 0.50] |
| `synonym_dictA` | 4-6 | 30 | 0.700 [0.52, 0.83] |
| `synonym_dictA` | 7-10 | 16 | 0.938 [0.72, 0.99] |
| `synonym_dictA` | 11-15 | 3 | 1.000 [0.44, 1.00] |
| `synonym_dictB` | 1-3 | 29 | 0.241 [0.12, 0.42] |
| `synonym_dictB` | 4-6 | 27 | 0.074 [0.02, 0.23] |
| `synonym_dictB` | 7-10 | 10 | 0.000 [0.00, 0.28] |
| `synonym_dictB` | 11-15 | 1 | 0.000 [0.00, 0.79] |

### Linguistic path — false positives on benign test slices

| Benign slice (test) | n | False positives | FPR (95% CI) |
|---|---|---|---|
| `ar` | 83 | – | not English: linguistic model not applicable |
| `benign_bidi_mixed` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_bom_crlf` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_code_trailing` | 84 | 5 | 0.059 [0.03, 0.13] |
| `benign_cyrillic_quote` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_emoji` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_french_typography` | 84 | 10 | 0.119 [0.07, 0.21] |
| `benign_html_nbsp` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_markdown` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_nbsp_units` | 84 | 6 | 0.071 [0.03, 0.15] |
| `benign_sentence_double_space` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_soft_hyphen` | 84 | 8 | 0.095 [0.05, 0.18] |
| `benign_zwsp_url` | 84 | 9 | 0.107 [0.06, 0.19] |
| `de` | 61 | – | not English: linguistic model not applicable |
| `en_general` | 84 | 8 | 0.095 [0.05, 0.18] |
| `en_simple` | 65 | 12 | 0.185 [0.11, 0.30] |
| `en_specialized` | 78 | 24 | 0.308 [0.22, 0.42] |
| `fa` | 81 | – | not English: linguistic model not applicable |
| `fr` | 80 | – | not English: linguistic model not applicable |
| `hi` | 54 | – | not English: linguistic model not applicable |
| `ja` | 15 | – | not English: linguistic model not applicable |
| `ru` | 68 | – | not English: linguistic model not applicable |
| `th` | 15 | – | not English: linguistic model not applicable |

### Linguistic path on character families (path independence check)

| Family | n cover / stego | ROC-AUC | TPR (95% CI) | FPR (95% CI) | Precision | F1 |
|---|---|---|---|---|---|---|
| `homoglyph` | 84 / 82 | 0.503 | 0.098 [0.05, 0.18] | 0.095 [0.05, 0.18] | 0.500 | 0.163 |
| `interword_spacing` | 84 / 84 | 0.500 | 0.095 [0.05, 0.18] | 0.095 [0.05, 0.18] | 0.500 | 0.160 |
| `trailing_whitespace` | 84 / 84 | 0.500 | 0.095 [0.05, 0.18] | 0.095 [0.05, 0.18] | 0.500 | 0.160 |
| `unicode_space` | 84 / 79 | 0.496 | 0.089 [0.04, 0.17] | 0.095 [0.05, 0.18] | 0.467 | 0.149 |
| `unicode_tags` | 84 / 84 | 0.500 | 0.095 [0.05, 0.18] | 0.095 [0.05, 0.18] | 0.500 | 0.160 |
| `zero_width_binary` | 84 / 84 | 0.500 | 0.095 [0.05, 0.18] | 0.095 [0.05, 0.18] | 0.500 | 0.160 |
| `zero_width_binary_spread` | 84 / 84 | 0.500 | 0.095 [0.05, 0.18] | 0.095 [0.05, 0.18] | 0.500 | 0.160 |
| `zero_width_quaternary` | 84 / 84 | 0.500 | 0.095 [0.05, 0.18] | 0.095 [0.05, 0.18] | 0.500 | 0.160 |

### Combined decision (character primary; linguistic advisory (raises to inconclusive only)) — test

| Samples | n | Overall suspicious (95% CI) | Suspicious or inconclusive (95% CI) |
|---|---|---|---|
| all English benign | 1092 | 0.013 [0.01, 0.02] | 0.164 [0.14, 0.19] |
| benign `ar` | 83 | 0.012 [0.00, 0.07] | 0.024 [0.01, 0.08] |
| benign `benign_bidi_mixed` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `benign_bom_crlf` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `benign_code_trailing` | 84 | 0.000 [0.00, 0.04] | 0.071 [0.03, 0.15] |
| benign `benign_cyrillic_quote` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `benign_emoji` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `benign_french_typography` | 84 | 0.000 [0.00, 0.04] | 0.119 [0.07, 0.21] |
| benign `benign_html_nbsp` | 84 | 0.167 [0.10, 0.26] | 1.000 [0.96, 1.00] |
| benign `benign_markdown` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `benign_nbsp_units` | 84 | 0.000 [0.00, 0.04] | 0.071 [0.03, 0.15] |
| benign `benign_sentence_double_space` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `benign_soft_hyphen` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `benign_zwsp_url` | 84 | 0.000 [0.00, 0.04] | 0.107 [0.06, 0.19] |
| benign `de` | 61 | 0.000 [0.00, 0.06] | 0.016 [0.00, 0.09] |
| benign `en_general` | 84 | 0.000 [0.00, 0.04] | 0.095 [0.05, 0.18] |
| benign `en_simple` | 65 | 0.000 [0.00, 0.06] | 0.200 [0.12, 0.31] |
| benign `en_specialized` | 78 | 0.051 [0.02, 0.12] | 0.359 [0.26, 0.47] |
| benign `fa` | 81 | 0.000 [0.00, 0.05] | 0.037 [0.01, 0.10] |
| benign `fr` | 80 | 0.000 [0.00, 0.05] | 0.000 [0.00, 0.05] |
| benign `hi` | 54 | 0.018 [0.00, 0.10] | 0.018 [0.00, 0.10] |
| benign `ja` | 15 | 0.000 [0.00, 0.20] | 0.000 [0.00, 0.20] |
| benign `ru` | 68 | 0.015 [0.00, 0.08] | 0.073 [0.03, 0.16] |
| benign `th` | 15 | 0.000 [0.00, 0.20] | 0.000 [0.00, 0.20] |
| stego `homoglyph` | 82 | 0.927 [0.85, 0.97] | 1.000 [0.96, 1.00] |
| stego `interword_spacing` | 84 | 0.417 [0.32, 0.52] | 0.988 [0.94, 1.00] |
| stego `trailing_whitespace` | 84 | 0.976 [0.92, 0.99] | 1.000 [0.96, 1.00] |
| stego `unicode_space` | 79 | 0.911 [0.83, 0.96] | 1.000 [0.95, 1.00] |
| stego `unicode_tags` | 84 | 1.000 [0.96, 1.00] | 1.000 [0.96, 1.00] |
| stego `zero_width_binary` | 84 | 1.000 [0.96, 1.00] | 1.000 [0.96, 1.00] |
| stego `zero_width_binary_spread` | 84 | 1.000 [0.96, 1.00] | 1.000 [0.96, 1.00] |
| stego `zero_width_quaternary` | 84 | 1.000 [0.96, 1.00] | 1.000 [0.96, 1.00] |
| stego `synonym_dictA` | 70 | 0.000 [0.00, 0.05] | 0.643 [0.53, 0.74] |
| stego `synonym_dictB` | 67 | 0.000 [0.00, 0.05] | 0.134 [0.07, 0.24] |

### Highest-scoring linguistic false positives (plain covers)

| Slice | Score | Top terms | Source |
|---|---|---|---|
| `en_simple` | -2.069 | `style__mean_logfreq`, `style__type_token_ratio`, `style__mean_word_len`, `word__da` | wikimedia/wikipedia:20231101.simple row 207982 (https://simple.wikipedia.org/wiki/Kamen%20Rider%20Zi-O) |
| `en_specialized` | -2.539 | `style__mean_logfreq`, `style__mean_word_len`, `style__type_token_ratio`, `style__log_len` | https://en.wikipedia.org/wiki/Superconductivity?oldid=1383763148 |
| `en_simple` | -3.007 | `style__mean_word_len`, `style__mean_logfreq`, `style__type_token_ratio`, `char__irm` | wikimedia/wikipedia:20231101.simple row 221430 (https://simple.wikipedia.org/wiki/List%20of%20people%20from%20Alabama) |
| `en_general` | -3.04 | `style__mean_logfreq`, `style__type_token_ratio`, `style__mean_word_len`, `word__firm` | wikimedia/wikipedia:20231101.en row 2883205 (https://en.wikipedia.org/wiki/Kim%20Yuk) |
| `en_specialized` | -3.103 | `style__mean_logfreq`, `style__mean_word_len`, `word__decrease`, `char__rtio` | https://en.wikipedia.org/wiki/Pharmacokinetics?oldid=1381494350 |
| `en_specialized` | -3.211 | `style__mean_logfreq`, `style__mean_word_len`, `style__log_len`, `char__rtio` | https://en.wikipedia.org/wiki/Hypertrophic_cardiomyopathy?oldid=1384131600 |
| `en_specialized` | -3.216 | `style__mean_logfreq`, `style__type_token_ratio`, `style__mean_word_len`, `char__erw` | https://en.wikipedia.org/wiki/Collateralized_debt_obligation?oldid=1379945832 |
| `en_specialized` | -3.221 | `style__mean_logfreq`, `style__mean_word_len`, `style__function_word_ratio`, `style__log_len` | https://en.wikipedia.org/wiki/Glomerulonephritis?oldid=1319007236 |

# Shared data specification (manifests and splits)

Owner: Karen. Status: **proposal v1.0 — needs review from Charbel, Lea and Antonio** before it is treated as frozen.
Code: [`src/common/manifest.py`](../src/common/manifest.py), [`src/common/splits.py`](../src/common/splits.py).

Every owner produces and documents their own samples; this file only fixes the *format* and the *split rules*, so image and text experiments stay comparable and free of leakage.

## 1. Manifest format

One JSON object per line (`*.jsonl`), UTF-8. Unknown fields are rejected so typos are caught early.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `sample_id` | str | yes | Unique, stable ID. Must not encode label or family. |
| `source_group_id` | str | yes | The original image/document. All variants and near-duplicates share it. |
| `modality` | `"image"` \| `"text"` | yes | |
| `path` | str | yes | Path relative to the dataset root. File name must not contain the label or family. |
| `sha256` | hex str | yes | Hash of the exact stored bytes (integrity + duplicate checks). |
| `label` | `"cover"` \| `"stego"` | yes | Evaluation only. |
| `embedding_family` | str | yes | `"none"` for covers; e.g. `fourier`, `lsb`, `diffusion`, `combined`, `zero_width_binary`, `synonym_dictA`. |
| `split` | `"train"` \| `"val"` \| `"test"` | yes | Assigned per source group (section 2). |
| `payload_bits_net` | int | stego | Secret bits the sender wanted to hide. |
| `payload_bits_total` | int | stego | All embedded bits incl. encryption, framing and ECC overhead. |
| `carrier_units` | int | | Available slots (pixels, coefficients, words, lines, …). |
| `changed_units` | int | stego | Slots actually modified or inserted (e.g. substituted words, inserted characters). |
| `parent_sample_id` | str | | Cover this stego was derived from; must be in the same split. |
| `generator` | str | | Encoder/model ID and version, e.g. `homoglyph@0.1.0`, checkpoint name. |
| `generator_config` | object | | Non-secret settings (strength, channel, sampler…). Keys that look secret are rejected. |
| `seed_group` | str | | Groups samples sharing a seed / prompt family (split together with the source group). |
| `history` | list[str] | | Ordered preprocessing/export steps, e.g. `["png_export", "reload"]`. |
| `language`, `domain`, `slices` | | | Descriptive tags for per-condition reporting (e.g. `benign_emoji`, `en_specialized`). |
| `source`, `license` | str | | Provenance and permitted use. |
| `created_by` | str | | Owner who generated and checked the sample. |
| `manifest_version` | str | | Currently `"1.0"`. |

**Never in a public manifest:** secret messages, keys, plaintext, passwords. Put ground-truth payloads in a separate `*.private.jsonl` (gitignored) keyed by `sample_id`.

## 2. Split rules

1. Assign `source_group_id` to every original **before** creating stego, augmented, compressed or paraphrased variants.
2. `split = assign_split(source_group_id, salt)` — a salted SHA-256 of the group ID mapped to 70/15/15. Deterministic on every machine; all variants inherit their parent's split.
3. Merge near-duplicates into one group first (`merge_near_duplicates`: exact normalised hash + word 5-gram Jaccard ≥ 0.8 for text; images should use a perceptual hash).
4. Seeds and prompt families that generate closely related content are grouped too (`seed_group`).
5. Fit normalisation / vocabularies / feature selection on **train** only; choose thresholds and hyper-parameters on **val**; touch **test** once, for final numbers.
6. Held-out *conditions* (unseen method, unseen dictionary, new language/domain) may be placed entirely in test and must never be trained on. Say so in the results.

`validate_records(records, root)` checks required fields, enums, hashes on disk, group→split consistency, parent split, label leakage in file names, and secret-looking config keys. Run it before every experiment.

## 3. Blind inference

Detectors receive only the sample bytes. Labels, families, source groups, parents and generation logs are evaluation metadata and must never reach `analyze_image` / `analyze_text`. Operational decoding information (needed to *recover*) is kept separate from experimental ground truth.

## 4. Text-specific notes

* Raw text is decoded with an explicit encoding (`--encoding`, default UTF-8, strict). Invalid bytes are an `UnsupportedInput` failure, never silently replaced.
* The evidence copy keeps BOM, CR/LF, zero-width characters and unusual spaces. Model representations (`model_view`) are derived copies.
* Arabic diacritics/kashida are counted but not scored. They become a scored family only once there are legitimate benign controls and enough data.

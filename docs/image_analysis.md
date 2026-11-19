# Image analysis

Antonio owns `src/image_analysis/`. The component analyzes one original image
without a recovery key, original cover, or ground-truth label. It returns the
shared `DetectionResult` format and has a CLI, HTTP endpoint, and website page.

## Three separate paths

1. **Known-format checks** recognize the browser `STEG` frame, the RGB `LSB1`
   frame, and the Fourier `FFT1` frame. Checks validate magic bytes, version
   where present, and bounded declared lengths. The latter two also report
   whether the extracted bytes start with the `E455` encryption header.
   These are format-specific framing checks. Authenticating or decrypting
   encrypted content requires the receiver's key. Deliberately forged framing
   can satisfy a format check.
2. **Statistical observations** measure per-channel bit balance, neighboring
   differences, small residual histograms, intensity-pair equalization, and
   block-frequency summaries. The intensity-pair statistic is the mean of
   `(even - odd)^2 / (even + odd)` for sufficiently populated pairs. It is a
   measurement, with no calibrated p-value or universal threshold.
3. **Experimental learned baseline** uses standardized residual/frequency
   features and a logistic decision function. It uses neither packet markers
   nor extraction results as features. Parameters are stored as a small,
   inspectable JSON file. Scores are uncalibrated and are not probabilities.

Recognized framing produces a suspicious result. A positive learned score
without recognized framing produces an inconclusive result. A negative
experimental score and absent framing produce no-evidence output, with an
explicit warning that other hiding methods can remain undetected. A missing
or invalid optional model leaves the format and statistics paths available.

The feature set is a small baseline. It is not a full SRM implementation or
an SRNet/CNN reproduction. Higher-capacity learned detectors need their own
training and validation.

## Run

```sh
python -m pip install -e .
python -m image_analysis received.png
python -m image_analysis samples/ --output image-results.jsonl
python web/server.py
```

Open **Image analysis** in the sidebar. Upload a still 8-bit PNG, JPEG, or
WebP up to 24 MiB, 4 megapixels, and 4096 pixels per side. Images need at least
32 pixels on each side. Analysis reads the original pixels without resizing
or re-encoding. The receiver remains the place to authenticate and decrypt.

```python
from image_analysis import analyze_file, analyze_image

result = analyze_file("received.png")
# Or pass an H x W x 3/4 RGB(A) uint8 NumPy array.
print(result.to_json())
```

`POST /api/image/analyze` accepts `{"image": "<base64 original file bytes>"}`
and returns the common result. Invalid images or unsupported dimensions return
422, oversized request bodies return 413, and malformed JSON returns 400.
Analysis accepts an image without a recovery key. Transparent images retain
their opaque-pixel mask for the browser-format check; transparency lies outside
the learned benchmark.

## Blind RGB LSB benchmark on photographs

Supply a CSV of clean, still, opaque 8-bit PNGs. Paths may be absolute or
relative to the CSV. Use a stable `source_group_id` for each original photo,
including its crops, edits, and other near-duplicates. For example:

```csv
path,source_group_id
photos/bridge.png,scene-001
photos/bridge_crop.png,scene-001
photos/forest.png,scene-002
```

```sh
python -m pip install -e ".[image-benchmark]"
python -m image_analysis.benchmark_lsb --covers covers.csv --output-dir data/generated/lsb_benchmark/run-01
```

Use a new output directory for each run. The command keeps the original pixel
dimensions. Each cover must meet the image analysis limits above and have
room for an 8,192-byte LSB payload plus its frame. Add enough independent
groups to populate both validation and test. The shared 70/15/15 hash split
keeps groups together regardless of CSV row order. Exact pixel duplicates in
the same group count once. Identical pixels under different IDs or likely
near-duplicates found by a perceptual difference hash stop the run for review.
The hash is a screening check. Group known relatives even when it misses them.

Each cover produces three matched stego PNGs with 64, 512, or 8,192 bytes of
deterministic synthetic payload and an 8-byte RGB LSB frame. Covers and stegos
are exported as RGB PNGs without source metadata. The command reloads every
PNG, checks its pixels, and verifies exact payload recovery for every stego.
That check is used to validate the dataset. Both baseline scores come from
each image's pixels alone, with packet recognition excluded.

- `samples/` and `manifest.jsonl` contain the verified PNGs and their shared
  manifest, including hashes, group splits, cover IDs, and payload sizes.
- `results.json` records split and recovery counts, the bundled model hash, and
  both detectors' thresholds, false positives on clean covers, and recall at
  each payload. Each threshold uses validation covers only and allows at most
  5% false positives there, including when scores are tied. The test false
  positive rate is measured on the same clean covers for all three payloads.
  Consumers can plot `detectors.<id>.test.by_payload` and read each detector's
  `test.false_positive_rate`. Recall and false positive rates are fractions.
- `recall_by_payload.svg` plots held-out recall against payload size and labels
  each detector with its observed test false positive rate.

The intensity-pair score is the negative mean channel imbalance, so more
equalized intensity pairs score higher. The other score is the bundled model's
frozen logistic output. The scores are uncalibrated. Report the test counts and
rates together, especially when few covers make the false positive estimate
coarse. A fixed byte count corresponds to different bits per pixel on photos
with different dimensions. Keep the train groups available for later models
and use the test groups for final evaluation after selecting settings.

## Regional LSB detector experiments

The regional methods focus on sequential RGB LSB replacement. They look for
locally increased last-bit disagreement among horizontal neighbors that share
their upper seven bits. They compare four window sizes near the start of the
image with adjacent windows and skip the first 32 pixels to exclude the RGB
LSB frame header. The statistical score is the largest standardized contrast.
Its cutoff is empirical, and the contrast is not a p-value or a probability.
The regional logistic model learns from the window contrasts, per-channel rates
and differences, and the fraction of pixels that supported the measurements.

```sh
python -m image_analysis.evaluate_lsb --development-covers covers.csv --test-covers holdout.csv --output-dir data/generated/lsb_benchmark/regional-run
```

Both CSVs use the grouped cover format above. Source group and duplicate checks
span both input sets. Only the development training groups fit the scaler and
model. Development validation covers set each cutoff with a 5% false-positive
target. The separate test CSV is reserved for evaluation, and development groups
assigned to `test` by the shared split are skipped. All four detectors see the
same decoded PNGs. The harness checks exact recovery independently of scoring.

The command writes `results.json` with false alarms, recall, and ROC-AUC by
payload and `regional_logistic.json` with the experimental model. Score the
artifact with `score_model` and `extract_local_features`, using an opaque RGB
PNG with at least 16,416 pixels. The regional feature schema is separate from
the bundled whole-image model's features. This experiment measures sequential
LSB at the tested payloads and should be evaluated again on other photo sources.

### Berkeley photo runs

Both runs decode photographs from the [BSDS500 archive](https://www2.eecs.berkeley.edu/Research/Projects/CS/vision/grouping/resources.html)
to RGB PNG without resizing, using the published image IDs as source groups.
The archive SHA-256 was
`97e49d31764f3912f0c4122707d53062ac9e783ba0f095e447a4d53c1a41af8e`.
The pilot split the 300 published train and validation photos using the shared
split rule. The regional run used the same 208 training and 53 validation
covers, then tested on the 200 photos from Berkeley's published test partition.

- Pilot: [results](../experiments/results/lsb_bsds500_pilot.json) and [recall plot](../experiments/results/lsb_bsds500_pilot.svg).
- Regional experiment: [results](../experiments/results/lsb_bsds500_regional.json) and [model weights](../experiments/results/lsb_regional_logistic.json).

## Training and evaluation

The bundled model is trained on a small subset of the
[University of Toronto CIFAR-10 mirror](https://huggingface.co/datasets/uoft-cs/cifar10).
Its original test Parquet pool supplies new, source-disjoint detector training,
validation, and held-out test groups. These are steganalysis splits, separate
from the original image-classification task.

Download `plain_text/test-00000-of-00001.parquet` from that repository. The
training command verifies SHA-256
`841389e6f2d64f28bf17310e430aebac20ec3ba611a3c5e231dc93c645ce84de`.

```sh
python -m pip install -e ".[image-training]"
python experiments/image/train_baseline.py --dataset cifar10-test.parquet
python -m unittest discover -s tests -p test_image_analysis.py -v
```

Default allocation is 320 training, 96 validation, and 128 held-out source
images, with exact duplicate images removed across splits. Sources are split
before deriving clean, 64-byte LSB, 8192-byte LSB, and Fourier examples. Native
32-pixel images are resized to 512 pixels before embedding. Every retained
example passes PNG export/reload; retained stego examples also pass exact
packet recovery. Embedding failures are counted in the report.

The scaler and logistic model are fitted on training groups. The decision
threshold comes from the 95th percentile of validation-cover scores. Held-out
metrics include ROC-AUC, precision, recall, F1, balanced accuracy, false-positive
rate, confusion matrices, ROC samples, and results for each embedding condition.
Results and source-group provenance are saved in
`experiments/results/image_baseline.json` and
`experiments/results/image_baseline_manifest.jsonl`.

This experiment-specific provenance log is not an exported dataset manifest
validated against `common.manifest`. The small benchmark uses seeded fixed
split counts rather than the proposed shared 70/15/15 hash allocation. It
filters exact source duplicates, but does not cluster perceptual near-duplicates;
related content may still inflate held-out performance. A shared dataset release
must implement that grouping, byte-level sample manifests, and validation before
its metrics are compared with other team experiments.

The bundled run retained 2,176 examples from 544 source groups, with no
embedding failures. On the 128 held-out source groups (512 examples), overall
ROC-AUC was 0.844, F1 was 0.805, recall was 68.8%, and the cover false-positive
rate was 6.25%. Results vary sharply by payload: 64-byte LSB recall was only
6.25% (ROC-AUC 0.531), while the sampled 8192-byte LSB and Fourier examples had
100% recall. These figures describe this small benchmark only. The format
recognizers are evaluated separately and do not contribute to learned scores.

This low-resolution, resized-image benchmark does not establish performance
on arbitrary photographs, generated carriers, JPEG processing, low payloads
outside the sampled conditions, or unfamiliar embedding schemes. Those require
additional held-out source and method evaluations. The website shows the model
as experimental and advisory.

Residual features and matched-source evaluation are informed by
[Fridrich and Kodovsky's rich-model work](https://dde.binghamton.edu/kodovsky/pdf/TIFS2012-SRM.pdf).
The original [CIFAR dataset page](https://www.cs.toronto.edu/~kriz/cifar.html)
documents the source images and their original split.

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

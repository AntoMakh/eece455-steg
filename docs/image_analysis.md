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

## Browser Sender benchmark

The browser benchmark drives the actual Sender form in a headless Chromium
browser on localhost. It scores the Sender's normalized cover PNG and the PNG
behind the download button for each synthetic message. It reopens every export
with the browser's PNG loader and verifies recovery before scoring. The harness
uses an isolated temporary account and blocks external browser requests.

```sh
python -m pip install -e ".[browser-benchmark]"
python -m playwright install chromium
python -m image_analysis.benchmark_sender --covers holdout.csv --exclude-covers development.csv --output-dir data/generated/lsb_benchmark/browser-run
```

The command runs from a repository checkout. The CSVs use the grouped cover
format above. Pass `--exclude-covers` again to audit for overlap against another
cohort. An installed Chromium-based browser can be selected with
`--browser-executable`. To repeat the cross-source check, use the lossless PNG
files from the [Kodak photo collection](https://r0k.us/graphics/kodak/) as the
test covers, one source group per photo, and audit against both Berkeley CSVs.

- **Known-format recognition** reads the browser packet signature, version, and
  length. It measures recognition of the Lackrypt format. It does not decrypt
  or authenticate the message.
- **Blind detection** gives each of the four frozen detectors one decoded PNG
  at a time, with no packet result, cover comparison, or key. The report uses
  the prior Berkeley validation thresholds unchanged and includes the actual
  false-positive rate, recall, and ROC-AUC on the submitted cohort.

The 64-, 512-, and 8,192-byte plaintexts occupy 101, 549, and 8,229 bytes
in the browser carrier, including the 21-byte header and 16-byte
authentication tag. The earlier Python benchmark labels its conditions by
raw payload size, so matching size labels compare equal message lengths
with different framing overhead. `results.json` keeps format recognition and
blind detection in separate sections. The `payload_bytes` field in each metric
row gives the submitted plaintext size. `samples.jsonl` records the cohort's
source groups, sample checksums, input sizes, and scores. It stores no keys or
messages. Cohort membership and cutoffs are fixed, while the Sender generates
a fresh key and nonce for each export, so exact score counts can vary on rerun.

The [Berkeley Sender run](../experiments/results/lsb_bsds500_browser_sender.json)
reuses the 200 published test photos from the regional benchmark so the carrier
implementation can be compared on the same source images. The
[Kodak Sender run](../experiments/results/lsb_kodak_browser_sender.json) uses
24 new photos and audits them against all 500 Berkeley source groups.
One false alarm on Kodak changes the reported rate by 4.2 percentage points.

The browser header matched all 672 exports across both runs and zero clean
covers. For blind detection, the regional logistic model flagged 62, 135, and
109 of 200 Berkeley exports per size, with 9 false alarms on 200 clean covers.
On Kodak it flagged 17, 20, and 19 of 24 exports per size, with zero false
alarms on 24 covers. At the same Berkeley decision cutoffs, the regional
statistic flagged zero exports at 8,192 plaintext bytes on either collection.
At that payload, browser LSB writes extend over 21,944 pixels and cover both
windows at every measured scale, weakening their contrast.

### Distant reference experiment

The follow-up keeps the adjacent comparisons at 128, 512, and 2,048 pixels.
For the 8,192-pixel window, it compares the same early region with pixels
24,576 through 32,767 in row-major order. The later region starts past the
21,944 pixels used by the largest browser message in this experiment. The
score is the maximum contrast across the four sizes, and the image needs at
least 32,768 pixels.

```sh
python -m image_analysis.benchmark_sender --covers holdout.csv --calibration-covers development.csv --output-dir data/generated/lsb_benchmark/distant-reference
```

The option adds the new statistic and sets each detector's cutoff using only
the development groups assigned to validation. After browser normalization,
the cutoff targets at most 5% false alarms on these clean covers. All detectors
then score the same held-out PNGs, with the existing model weights. The
command saves the calibration scores alongside the per-image test scores.
Both photo collections from the initial Sender benchmark are used again as
follow-up comparisons.

All five detectors flagged 2 of the 53 clean validation photos. On the
[Berkeley follow-up](../experiments/results/lsb_bsds500_distant_reference.json),
moving the reference raised 8,192-byte recall from 0/200 to 103/200 and
false alarms from 12/200 to 19/200. On the
[Kodak follow-up](../experiments/results/lsb_kodak_distant_reference.json),
large-message recall rose from 0/24 to 21/24, with 1/24 false alarms for both
statistics. Berkeley 64-byte ROC-AUC changed from 0.645 to 0.650, so the
gain is concentrated in the large-message condition. The regional logistic
model matched or exceeded its recall at every size and flagged fewer clean
photos on both collections.

This experiment places the later reference outside the tested payload range.
Longer sequential messages can reach that reference. The two cohorts have
already informed development, so a fresh photo collection is needed for a
final comparison of detector variants.

### Sender-trained model comparison

Two logistic models train on the same Sender cover and stego PNGs from the
Berkeley training groups. They use the same training weights, with 64-byte
examples receiving twice the weight of the other stego sizes and clean covers
balancing the total stego weight. One model uses the original regional
features. The other adds the 8,192-pixel distant reference contrast as a
single feature. The prior regional model is included as a frozen control.

Each model's cutoff is set using only the 53 clean Sender-normalized Berkeley
validation covers. The fresh holdout is first scored after all cutoffs have
been set. Every Sender stego export is reopened and verified by browser
recovery. The models see pixel features from one image at a time. The
primary metric is 64-byte recall alongside false alarms. The report also
includes recall at the larger sizes and the standardized partial ROC-AUC
over the first 5% of the false-positive range.

```sh
python -m image_analysis.evaluate_sender_models --development-covers development.csv --test-covers fresh-holdout.csv --exclude-covers berkeley-test.csv --exclude-covers kodak.csv --output-dir data/generated/lsb_benchmark/sender-models
```

For the holdout, use all 100 photos in the [DIV2K validation bicubic ×2
archive](https://data.vision.ee.ethz.ch/cvl/DIV2K/), keeping their published
pixel dimensions. The archive SHA-256 is
`60eed9875c697df51204aa579e2a699e1d5215095788a097ff54dd17e2664d57`.
Decode the 100 PNGs to opaque RGB and use the published image ID, prefixed
with `div2k-`, as the source group in the cover CSV. This benchmark uses
the DIV2K validation partition as an independent
test set for steganalysis. The output includes loadable model artifacts,
calibration scores, and per-image test scores for all three models.

On the [DIV2K holdout run](../experiments/results/lsb_div2k_sender_models.json),
each model flagged 2 of 53 validation covers. The run recovered all 624
training exports and all 300 holdout exports.

| Model | Clean photos flagged | 64-byte caught | 512-byte caught | 8,192-byte caught |
| --- | ---: | ---: | ---: | ---: |
| Frozen regional | 5/100 | 37/100 | 69/100 | 54/100 |
| Retrained on Sender | 10/100 | 53/100 | 72/100 | 55/100 |
| Retrained on Sender with distant contrast | 8/100 | 49/100 | 70/100 | 65/100 |

At the validation cutoffs, the added feature improved large-message recall
and reduced false alarms relative to the otherwise identical refit. Both
refits exceeded the intended false-alarm rate on DIV2K. Comparing the test
ROC curves at five false alarms per 100 clean photos gives 64-byte recall
of 37%, 40%, and 45%, respectively. This comparison measures ranking at
the same false-alarm rate. The cutoffs used in the table come from Berkeley
validation photos. The frozen model remains the reference for the current
5% operating target. The two refits are archived as
[regional](../experiments/results/lsb_sender_regional.json) and
[regional with distant contrast](../experiments/results/lsb_sender_regional_distant.json).

## Shared LSB and Fourier benchmark

The benchmark runs the browser LSB Sender and the production Fourier Sender
and Receiver handlers on matched photos. An export adapter supplies payload
sizes, capacity, export with exact recovery, and carrier usage. The runner
handles source grouping, saved PNGs, manifest checks, scoring, and plots.
Measurements take decoded pixels as input. Recovery keys, messages, and
encoder labels are excluded from model inputs and saved results.

```sh
python -m pip install -e ".[image-benchmark,browser-benchmark]"
python -m playwright install chromium
python -m image_analysis.evaluate_methods --development-covers berkeley-dev.csv --calibration-covers kodak.csv --calibration-covers div2k.csv --exclude-covers berkeley-test.csv --test-covers fresh-holdout.csv --output-dir data/generated/lsb_benchmark/image-methods
```

Berkeley development source groups supply training and the main validation
partition. Kodak and DIV2K add clean calibration photos. The 200-photo
[Open Images test partition sample](https://storage.googleapis.com/openimages/web/download_v7.html)
is selected by SHA-256 ordering of the published IDs. To reproduce it, run
`experiments/image/prepare_open_images.py` with the Berkeley development,
Berkeley test, Kodak, and DIV2K manifests as four `--exclude-covers` inputs.
The Open Images metadata SHA-256 is
`de55c6b8cbda32a79f4a20f28572d54e9c49d527a4006725675764074a51a36d`.

Fourier scoring measures alignment of the blue-channel FFT coefficients to
the encoder's frequency grid and uses other channels and later blocks as
references. It skips the packet header blocks. The trained model adds
spatial residual features. LSB evaluation includes fixed-prefix and
whole-image pairs-of-values chi-square and regular–singular contrast.
The chi-square score is a normalized imbalance measurement with an
empirical cutoff. The RS contrast measures changes in neighboring intensity
differences under regular and shifted bit flips. [Pairs-of-values paper](https://users.ece.cmu.edu/~adrian/487-s06/westfeld-pfitzmann-ihw99.pdf)
and [RS paper](https://dde.binghamton.edu/publications/acm_2001_03.pdf).

`results.json` reports validation cutoffs, actual false alarms, and flag
rates for both embedding methods. Capacity exclusions and encoding failures
have their own counts. `manifest.jsonl` and `scores.jsonl` identify saved
samples without payloads or keys. The SVG shows the coefficient distribution
on covers and their matched 32-byte Fourier exports.

The [Open Images run](../experiments/results/lsb_fourier_open_images.json)
used 208 training covers, 177 calibration covers, and 200 fresh test covers.
All 1,400 test exports recovered successfully. The 64- and 128-byte Fourier
conditions exceeded capacity on all 208 Berkeley training covers and fit all
200 test covers. The Fourier model was fitted at 16 and 32 bytes.

| Detector | Primary test condition | Exports flagged | Clean photos flagged |
| --- | --- | ---: | ---: |
| Fourier grid | Fourier, 32 bytes | 200/200 | 6/200 |
| Fourier logistic | Fourier, 32 bytes | 200/200 | 9/200 |
| LSB pairs-of-values chi-square | LSB, 64 bytes | 24/200 | 8/200 |
| LSB regular–singular | LSB, 64 bytes | 168/200 | 13/200 |
| LSB frozen regional model | LSB, 64 bytes | 88/200 | 18/200 |
| LSB Sender-trained model with RS | LSB, 64 bytes | 172/200 | 12/200 |

The Fourier grid statistic is the course reference for Lackrypt's Fourier
method. It flagged all 800 Fourier test exports across the four sizes. It
also flagged 22 of 600 LSB exports. The Fourier logistic model matched its
recall and flagged three additional clean photos. The LSB model with RS
improved small-message recall, but its 6% clean false-alarm rate exceeded
the course target at the original cutoff. The LSB candidates remain
experimental. [Frequency-grid
plot](../experiments/results/fourier_grid_open_images.svg)

The image endpoint returns method-specific results under
`details.detectors`. The existing framing, statistical summary, and
bundled learned result remain available. A standalone blind flag is advisory
in the overall decision. Each method result includes its version, cutoff,
support warnings, and benchmark summary.

The Sender-trained LSB method (`details.detectors.lsb_sender_rs`) now
flags scores at or above `1.891554286917281`. Its learned weights and
raw scores stay the same. The generic whole-image score in
`details.learned` uses its own model and cutoff.

For a new image method, add its export adapter, pixel measurement provider,
and detector registration. Run the same experiment to validate its cutoff
on clean covers and to check for confusion with the existing methods.

For a new carrier collection, run `image_analysis.evaluate_methods` with
`--frozen-run` pointing to the trained run. For diffusion, prepare the group
CSV using `experiments/image/prepare_diffusion_transfer.py` in a diffusion
environment. For the current text Sender, run
`experiments/text/evaluate_sender.py` against the checked-in test manifest.

On [12 generated diffusion carriers](../experiments/results/lsb_fourier_diffusion_transfer.json),
the frozen Fourier grid cutoff flagged all 48 Fourier exports. The LSB
model with RS flagged all 36 LSB exports. Neither flagged a clean carrier.
Each carrier came from a distinct seed of the same unconditional checkpoint,
so these counts describe a small pilot with one generator.

The [text Sender review](../experiments/results/zero_width_sender_review.json)
verified 288 TXT exports, and the character detector flagged all 288. The
overall detector flagged 7 of 684 ordinary text covers and 14 of 1,008
benign formatting controls. The linguistic path alone flagged 94 of the
formatting controls, which supports its advisory role. The 12 sampled Persian
covers already used characters reserved by the encoder and could not be used
for paired embedding. They remained part of the clean controls.

## Stricter LSB cutoff on fresh photos

`python -m image_analysis.recalibrate_lsb` uses the fixed Sender-trained
regional model with regular–singular features. It reads only clean validation
scores from the earlier LSB and Fourier study. The new cutoff targets at
most 2.5% false alarms across the pooled validation photos and 5% within
each validation source. The frozen weights score both cutoffs on the same
fresh Sender exports.

```sh
python -m image_analysis.recalibrate_lsb --validation-study path/to/lsb-fourier-open-images --covers fresh-holdout.csv --exclude-covers previously-used-covers.csv --output data/generated/lsb-recalibration.json
```

Pass `--exclude-covers` for every prior photo manifest. The Open Images run
used the next eligible test photos in stable hash order after excluding prior
sources and duplicates. The benchmark verifies message recovery after PNG
reload and reports exact 95% intervals for both flag rates. It reads the
previous cutoff from the archived study model so reruns compare the same
two operating points after the stricter cutoff is enabled in the API. The
JSON report uses `current` for the archived cutoff.

| Cutoff | Clean images flagged | 64-byte caught | 512-byte caught | 8,192-byte caught |
| --- | ---: | ---: | ---: | ---: |
| Previous (0.8364) | 12/200 | 175/200 | 193/200 | 197/200 |
| Stricter (1.8916) | 3/200 | 158/200 | 173/200 | 184/200 |

The stricter cutoff reduced the observed false-alarm rate from 6% to
1.5%, with an exact 95% interval of 0.31% to 4.32%. It still caught 79%
of 64-byte messages. All 600 stego exports recovered exactly after PNG
reload. The holdout uses fresh photos from the same Open Images collection.
[Results](../experiments/results/lsb_open_images_recalibration.json)

### Transfer to a different photo collection

The transfer check held the weights and both cutoffs fixed and scored the
professional and mobile validation photos from CLIC 2020. The runs used
native-resolution RGB pixels, kept each cover with its matched exports, and
checked exact pixels and difference hashes against the earlier photo
manifests. The mobile audit also included the professional covers.
Both cutoffs scored the same exports in each run. Sender generates fresh
encryption randomness on reruns, so individual stego scores can vary.
[CLIC professional archive](https://downloads.compression.cc/clic2020_professional_valid.zip)
· [CLIC mobile archive](https://downloads.compression.cc/clic2020_mobile_valid.zip)

Use `experiments/image/prepare_clic.py` with the desired archive and repeat
`--exclude-covers` for each prior manifest. The downloaded archives used
for these runs have SHA-256 fingerprints
`e56568e20ead6bd215b313fed260d1c98b9ba863540039f00892ab67b1e39baf`
(professional) and
`cf6b126310f1d1aeb6b35bd7326325f6810e3b0420a5b34cd4412b0a93563121`
(mobile).

| Photo set | Cutoff | Clean flagged | 64-byte caught | 512-byte caught | 8,192-byte caught |
| --- | --- | ---: | ---: | ---: | ---: |
| Professional | Previous | 3/41 | 30/41 | 40/41 | 40/41 |
| Professional | Stricter | 2/41 | 28/41 | 37/41 | 36/41 |
| Mobile | Previous | 7/61 | 46/61 | 56/61 | 58/61 |
| Mobile | Stricter | 2/61 | 34/61 | 48/61 | 56/61 |
| Combined | Previous | 10/102 | 76/102 | 96/102 | 98/102 |
| Combined | Stricter | 4/102 | 62/102 | 85/102 | 92/102 |

The stricter cutoff reduced the observed false-alarm rate from 9.8% to
3.9% and reduced 64-byte recall from 74.5% to 60.8%. The pooled exact 95%
interval for the stricter false-alarm rate is 1.1% to 9.7%, so the sample
leaves uncertainty around the 5% target. All 306 stego PNGs recovered
successfully.
[Professional transfer report](../experiments/results/lsb_clic_professional_transfer.json)
· [Mobile transfer report](../experiments/results/lsb_clic_mobile_transfer.json)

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

"""Review the existing text detector on real Sender exports and benign controls."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import runpy

from common.errors import CapacityExceeded, UnsupportedInput
from common.manifest import read_manifest, sha256_bytes, sha256_file
from text_analysis.analyze import _load_model, combine, load_config
from text_analysis.char_detector import detect_characters
from text_analysis.evidence import TextEvidence
from text_analysis.linguistic import detect_linguistic

ROOT = Path(__file__).resolve().parents[2]
SIZES = (8, 32, 128)


def evaluate(manifest, dataset):
    server = runpy.run_path(str(ROOT / "web" / "server.py"))
    config = load_config()
    model, warning = _load_model(config)
    counts = defaultdict(Counter)
    used = Counter()
    exclusions = defaultdict(Counter)
    recoveries = 0

    def tally(category, raw):
        evidence = TextEvidence.from_bytes(raw, encoding=config.encoding)
        character = detect_characters(evidence, config.char).decision
        linguistic = detect_linguistic(evidence, model).decision
        counts[category]["overall:" + combine(character, linguistic)] += 1
        counts[category]["character:" + character] += 1
        counts[category]["linguistic:" + linguistic] += 1

    for record in read_manifest(manifest):
        if record.split != "test" or record.label != "cover":
            continue
        raw = (dataset / record.path).read_bytes()
        if sha256_bytes(raw) != record.sha256:
            raise ValueError(f"Checksum mismatch for {record.sample_id}.")
        control = next((name for name in record.slices if name.startswith("benign_")), None)
        if control:
            tally(control, raw)
            continue
        language = record.language or "unknown"
        tally(f"clean:{language}", raw)
        if used[language] >= 12:
            continue
        used[language] += 1
        for size in SIZES:
            message = "x" * size
            try:
                result = server["hide_text"]({"cover": raw.decode("utf-8"), "message": message})
            except (UnsupportedInput, CapacityExceeded) as error:
                exclusions[f"{language}:{size}"][type(error).__name__] += 1
                continue
            exported = result["text"].encode("utf-8")
            if server["recover_text"]({"text": exported.decode("utf-8"), "key": result["key"]})["message"] != message:
                raise ValueError(f"Sender TXT failed recovery at {record.sample_id}.")
            recoveries += 1
            tally(f"stego:{language}:{size}", exported)
    return {
        "schema": "text-analysis.sender-review.v1",
        "source_manifest_sha256": sha256_file(manifest),
        "config_sha256": sha256_file(config.config_source),
        "linguistic_model_available": model is not None,
        "linguistic_model_warning": warning,
        "verified_exports": recoveries,
        "embedding_exclusions": dict(sorted(exclusions.items())),
        "decisions": dict(sorted(counts.items())),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "data/manifests/text_v1.jsonl.gz")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/generated/text")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.manifest, args.dataset)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(f"Verified {result['verified_exports']} Sender TXT exports.")


if __name__ == "__main__":
    main()

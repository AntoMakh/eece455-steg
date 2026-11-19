"""Shared experiment manifest specification (owner: Karen; proposal 7.1).

One JSON object per line (JSONL). A manifest describes samples; it never
contains secret messages or keys. Ground truth that must stay private
(payload bytes, keys, generation logs with secrets) goes into a separate
`*.private.jsonl` file keyed by `sample_id`, which is gitignored.

Rules enforced by `validate_records`:
  * required fields present, enums valid, sha256 well-formed;
  * `split` is assigned per `source_group_id` (all variants of one source share
    a split) -- see `common.splits`;
  * stego samples name their `embedding_family` and cover samples use "none";
  * `parent_sample_id`, when set, refers to a sample in the same split;
  * no field name or value looks like a secret (message/key/password).

Inference code must not read any manifest field other than the sample path:
labels, families, source groups and parents are evaluation-only metadata.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Iterable, Iterator

MANIFEST_VERSION = "1.0"

MODALITIES = {"image", "text"}
LABELS = {"cover", "stego"}
SPLITS = {"train", "val", "test"}

# Field names that must never appear in a public manifest.
_FORBIDDEN_KEYS = re.compile(r"(secret|message|plaintext|password|private_key|^key$|_key$)", re.I)


@dataclass
class ManifestRecord:
    # --- identity -------------------------------------------------------
    sample_id: str  # unique, stable; must not encode the label
    source_group_id: str  # original document/image (and its near-duplicates)
    modality: str  # "image" | "text"
    path: str  # relative path to the sample file
    sha256: str  # hash of the exact stored bytes
    # --- ground truth (evaluation only) ---------------------------------
    label: str  # "cover" | "stego"
    embedding_family: str  # "none" for covers, e.g. "zero_width_binary"
    split: str  # "train" | "val" | "test"
    # --- payload measurement --------------------------------------------
    payload_bits_net: int = 0  # secret bits the user wanted to hide
    payload_bits_total: int = 0  # embedded bits incl. framing/ECC/encryption
    carrier_units: int = 0  # e.g. words, lines, pixels available
    changed_units: int = 0  # units actually modified/inserted by embedding
    # --- provenance -----------------------------------------------------
    parent_sample_id: str | None = None  # cover this stego was derived from
    generator: str = ""  # tool/encoder id + version, or model checkpoint
    generator_config: dict[str, Any] = field(default_factory=dict)  # no secrets
    seed_group: str | None = None  # groups samples sharing a seed/prompt family
    history: list[str] = field(default_factory=list)  # preprocessing/export steps
    # --- descriptive slices for analysis --------------------------------
    language: str | None = None  # BCP-47, e.g. "en", "fa", "ar"
    domain: str | None = None  # e.g. "encyclopedia", "social", "medical"
    slices: list[str] = field(default_factory=list)  # e.g. ["benign_zwnj"]
    source: str | None = None  # URL / dataset id / revision
    license: str | None = None
    created_by: str | None = None  # owner who generated/checked the sample
    manifest_version: str = MANIFEST_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ManifestRecord":
        known = {f.name for f in fields(cls)}
        unknown = set(d) - known
        if unknown:
            raise ValueError(f"unknown manifest fields: {sorted(unknown)}")
        return cls(**d)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_manifest(records: Iterable[ManifestRecord], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in records:
            fh.write(json.dumps(r.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")


def read_manifest(path: str | Path) -> Iterator[ManifestRecord]:
    """Read a manifest; `.jsonl.gz` files are decompressed transparently."""
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                yield ManifestRecord.from_dict(json.loads(line))
            except Exception as exc:  # noqa: BLE001 - re-raise with location
                raise ValueError(f"{path}:{line_no}: {exc}") from exc


def _walk_keys(obj: Any) -> Iterator[str]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_keys(v)


def validate_records(records: list[ManifestRecord], root: str | Path | None = None) -> list[str]:
    """Return a list of human-readable problems (empty list == valid).

    If `root` is given, file existence and sha256 are verified too.
    """
    problems: list[str] = []
    by_id: dict[str, ManifestRecord] = {}
    group_split: dict[str, str] = {}

    for r in records:
        where = f"sample {r.sample_id!r}"
        if r.sample_id in by_id:
            problems.append(f"{where}: duplicate sample_id")
        by_id[r.sample_id] = r
        if r.modality not in MODALITIES:
            problems.append(f"{where}: modality {r.modality!r} not in {sorted(MODALITIES)}")
        if r.label not in LABELS:
            problems.append(f"{where}: label {r.label!r} not in {sorted(LABELS)}")
        if r.split not in SPLITS:
            problems.append(f"{where}: split {r.split!r} not in {sorted(SPLITS)}")
        if not re.fullmatch(r"[0-9a-f]{64}", r.sha256 or ""):
            problems.append(f"{where}: sha256 is not a 64-char hex digest")
        if r.label == "cover" and r.embedding_family != "none":
            problems.append(f"{where}: cover must have embedding_family 'none'")
        if r.label == "stego" and r.embedding_family in ("", "none"):
            problems.append(f"{where}: stego must name its embedding_family")
        if r.label == "stego" and r.payload_bits_total < r.payload_bits_net:
            problems.append(f"{where}: payload_bits_total < payload_bits_net")
        if r.label.lower() in Path(r.path).name.lower() or r.embedding_family.lower() in (
            Path(r.path).name.lower() if r.embedding_family != "none" else ""
        ):
            problems.append(f"{where}: file name leaks label/family ({r.path})")
        for k in _walk_keys(r.generator_config):
            if _FORBIDDEN_KEYS.search(k):
                problems.append(f"{where}: generator_config key {k!r} looks secret")
        prev = group_split.setdefault(r.source_group_id, r.split)
        if prev != r.split:
            problems.append(
                f"{where}: source group {r.source_group_id!r} appears in both {prev!r} and {r.split!r}"
            )
        if root is not None:
            p = Path(root) / r.path
            if not p.exists():
                problems.append(f"{where}: file missing: {p}")
            elif sha256_file(p) != r.sha256:
                problems.append(f"{where}: sha256 mismatch for {p}")

    for r in records:
        if r.parent_sample_id:
            parent = by_id.get(r.parent_sample_id)
            if parent is None:
                problems.append(f"sample {r.sample_id!r}: parent {r.parent_sample_id!r} not in manifest")
            elif parent.split != r.split:
                problems.append(f"sample {r.sample_id!r}: parent is in split {parent.split!r}")
    return problems

"""Source-group split rules (owner: Karen; proposal 7.1).

1. Every original document/image gets a stable `source_group_id` BEFORE any
   stego, augmented, compressed or paraphrased variant is created.
2. The split is a deterministic function of (source_group_id, salt), so all
   variants of one source land in the same split, on every machine.
3. Near-duplicates are merged into one group before splitting
   (`merge_near_duplicates`).
4. Fit normalisation/feature selection on train only; choose thresholds and
   hyper-parameters on val; freeze test before final comparisons.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from typing import Iterable, Mapping, Sequence

DEFAULT_RATIOS = (("train", 0.70), ("val", 0.15), ("test", 0.15))
DEFAULT_SALT = "eece455-v1"


def assign_split(
    source_group_id: str,
    salt: str = DEFAULT_SALT,
    ratios: Sequence[tuple[str, float]] = DEFAULT_RATIOS,
) -> str:
    """Deterministically map a source group to a split via a salted hash."""
    total = sum(r for _, r in ratios)
    digest = hashlib.sha256(f"{salt}\x00{source_group_id}".encode("utf-8")).digest()
    u = int.from_bytes(digest[:8], "big") / 2**64 * total
    acc = 0.0
    for name, r in ratios:
        acc += r
        if u < acc:
            return name
    return ratios[-1][0]


def check_group_leakage(group_of: Mapping[str, str], split_of: Mapping[str, str]) -> list[str]:
    """Given sample->group and sample->split, list groups spanning >1 split."""
    seen: dict[str, set[str]] = defaultdict(set)
    for sample, group in group_of.items():
        seen[group].add(split_of[sample])
    return [g for g, s in seen.items() if len(s) > 1]


_WS = re.compile(r"\s+")
_INVIS = re.compile("[­͏؜ᅟᅠ឴឵᠎​-‏‪-‮⁠-⁯ㅤ﻿ﾠ]")


def dedup_key(text: str) -> str:
    """Normalised text used for duplicate checks (never for evidence)."""
    t = unicodedata.normalize("NFKC", text)
    t = _INVIS.sub("", t)
    t = _WS.sub(" ", t).strip().lower()
    return t


def _shingles(text: str, k: int = 5) -> set[str]:
    words = dedup_key(text).split()
    if len(words) < k:
        return {" ".join(words)}
    return {" ".join(words[i : i + k]) for i in range(len(words) - k + 1)}


def merge_near_duplicates(
    texts: Mapping[str, str], groups: Mapping[str, str], threshold: float = 0.8
) -> dict[str, str]:
    """Return sample->group where groups of near-duplicate texts are merged.

    Uses exact normalised-hash matching plus word 5-gram Jaccard similarity.
    Quadratic in the number of samples: intended for corpora of a few thousand
    documents. Use MinHash/LSH if the corpus grows.
    """
    parent = {g: g for g in set(groups.values())}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    ids = list(texts)
    exact: dict[str, str] = {}
    shingles = {}
    for sid in ids:
        h = hashlib.sha256(dedup_key(texts[sid]).encode()).hexdigest()
        if h in exact:
            union(groups[exact[h]], groups[sid])
        else:
            exact[h] = sid
        shingles[sid] = _shingles(texts[sid])
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if find(groups[a]) == find(groups[b]):
                continue
            sa, sb = shingles[a], shingles[b]
            inter = len(sa & sb)
            if inter and inter / len(sa | sb) >= threshold:
                union(groups[a], groups[b])
    return {sid: find(groups[sid]) for sid in ids}


def split_counts(splits: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for s in splits:
        out[s] += 1
    return dict(out)

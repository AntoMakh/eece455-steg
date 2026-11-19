"""Build the text steganalysis dataset + manifest from the fetched corpus.

    python experiments/text/build_dataset.py --raw data/raw/text --out data/generated/text \
        --manifest data/manifests/text_v1.jsonl --private data/private/text_payloads.private.jsonl

Order of operations follows the shared split rules (common.splits):
  1. clean articles and cut passages; source group = Wikipedia page;
  2. merge near-duplicate passages across pages into one group;
  3. assign split per group (held-out-condition slices -> test only);
  4. only then derive stego and benign-template variants, which inherit the
     split of their parent cover.

File names are random-looking IDs that leak neither label nor family.
Payload bytes go only to the *private* file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import textwrap
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from common.errors import StegError  # noqa: E402
from common.manifest import ManifestRecord, sha256_bytes, validate_records, write_manifest  # noqa: E402
from common.splits import assign_split, merge_near_duplicates  # noqa: E402
from text_analysis.encoders import (  # noqa: E402
    FAMILIES,
    SynonymEncoder,
    get_encoder,
    load_synonym_pairs,
    split_synonym_pairs,
)

CHAR_FAMILIES = [f for f in FAMILIES if f != "synonym"]
HELD_OUT_SLICES = {"en_simple", "en_specialized", "fa", "ar", "hi", "fr", "de", "ru", "ja", "th"}
PAYLOAD_SIZES = [1, 2, 4, 8, 16]
CREATED_BY = "karen/text_analysis"

_HEADING = re.compile(r"^\s*=+\s*.*?\s*=+\s*$")
_SKIP_SECTIONS = {"references", "external links", "see also", "notes", "further reading", "bibliography", "sources",
                  "منابع", "پیوند به بیرون", "المراجع", "وصلات خارجية", "संदर्भ", "références", "liens externes",
                  "einzelnachweise", "weblinks", "литература", "ссылки", "примечания", "脚注", "参考文献", "อ้างอิง"}


def clean_article(text: str) -> list[str]:
    """Paragraphs with headings and reference sections removed."""
    paras: list[str] = []
    skipping = False
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if _HEADING.match(line):
            name = line.strip("= \t").lower()
            skipping = name in _SKIP_SECTIONS
            continue
        if skipping:
            continue
        line = re.sub(r"[ \t]+", " ", line).strip()
        if len(line) >= 40:
            paras.append(line)
    return paras


def cut_passages(paras: list[str], lang: str, max_passages: int, rng: random.Random) -> list[list[str]]:
    unit = (lambda p: len(p) // 4) if lang in ("ja", "th") else (lambda p: len(p.split()))
    lo, hi = (300, 550) if lang == "en" else (160, 330)
    passages: list[list[str]] = []
    cur: list[str] = []
    n = 0
    for p in paras:
        if unit(p) > hi:  # split long paragraphs at sentence boundaries
            sents = re.split(r"(?<=[.!?。])\s+", p)
            chunk = ""
            for s in sents:
                if chunk and unit(chunk + " " + s) > hi:
                    cur.append(chunk)
                    n += unit(chunk)
                    chunk = s
                    if n >= lo:
                        passages.append(cur)
                        cur, n = [], 0
                else:
                    chunk = (chunk + " " + s).strip()
            if chunk:
                cur.append(chunk)
                n += unit(chunk)
        else:
            cur.append(p)
            n += unit(p)
        if n >= lo:
            passages.append(cur)
            cur, n = [], 0
    if len(passages) > max_passages:
        passages = rng.sample(passages, max_passages)
    return passages


def render(paras: list[str], wrap: bool) -> str:
    if wrap:
        return "\n\n".join(textwrap.fill(p, width=76, break_long_words=False, break_on_hyphens=False) for p in paras) + "\n"
    return "\n\n".join(paras) + "\n"


# ------------------------------------------------------- benign templates
EMOJI = ["👩‍💻", "👨‍👩‍👧", "❤️", "👍🏽", "🏳️‍🌈", "🇱🇧", "🏴\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f",
         "1️⃣", "☺️", "🧑🏾‍🔬", "👁️‍🗨️", "🙂", "🎉", "✌️"]


def _sentences_end_positions(text: str) -> list[int]:
    return [m.end() - 1 for m in re.finditer(r"[a-z]\.(?=\s)", text)]


def benign_variants(cover: str, rng: random.Random) -> dict[str, str]:
    out: dict[str, str] = {}
    ends = _sentences_end_positions(cover)

    # emoji with ZWJ sequences, VS16, skin tones, flags, keycaps
    t = cover
    for pos in sorted(rng.sample(ends, min(3, len(ends))), reverse=True):
        t = t[: pos + 1] + " " + " ".join(rng.sample(EMOJI, 2)) + t[pos + 1 :]
    out["benign_emoji"] = t

    # Markdown: heading, list and a few hard line breaks (two trailing spaces)
    lines = cover.split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.strip() and i + 1 < len(lines) and lines[i + 1].strip()]
    for i in rng.sample(idx, min(3, len(idx))):
        lines[i] = lines[i] + "  "
    out["benign_markdown"] = "# Notes\n\n" + "\n".join(lines) + "\n- first point\n- second point\n"

    # French typography (narrow NBSP / NBSP) and number grouping
    fr = " Comme on dit : « c'est la vie » ! Environ 12 345 personnes, soit 50 %, et 3 000 km."
    t = cover.rstrip("\n")
    out["benign_french_typography"] = t + fr + "\n"

    # numbers/units bound with NBSP; abbreviations
    t = re.sub(r"\b(\d{1,4}) (km|kg|m|cm|mm|years|people|%)\b", lambda m: m.group(1) + " " + m.group(2), cover)
    t = t.rstrip("\n") + " See p. 12 and Dr. Smith, about 5 km away, on 3 May.\n"
    out["benign_nbsp_units"] = t

    # soft hyphens inside long words
    words = list(re.finditer(r"\b[A-Za-z]{10,}\b", cover))
    t = cover
    for m in sorted(rng.sample(words, min(5, len(words))), key=lambda m: -m.start()):
        k = m.start() + len(m.group(0)) // 2
        t = t[:k] + "­" + t[k:]
    out["benign_soft_hyphen"] = t

    # bidirectional text with directional marks
    out["benign_bidi_mixed"] = cover.rstrip("\n") + " The Arabic name ‏القاهرة‏ (al-Qāhira) means “the Victorious”.\n"

    # BOM + CRLF line endings (Windows editors)
    out["benign_bom_crlf"] = "﻿" + cover.replace("\n", "\r\n")

    # two spaces after sentences (typing convention)
    out["benign_sentence_double_space"] = re.sub(r"([a-z]\.) (?=[A-Z])", r"\1  ", cover)

    # code snippet with indentation and sloppy trailing whitespace
    code = "\n\n    def area(r):   \n        return 3.14159 * r * r \n\n    print(area(2))\t\n"
    out["benign_code_trailing"] = cover.rstrip("\n") + code

    # HTML copy-paste: &nbsp; between some ordinary words (expected hard case)
    gaps = [m.start() for m in re.finditer(r"(?<=\w) (?=\w)", cover)]
    t = list(cover)
    for g in rng.sample(gaps, max(1, len(gaps) // 30)):
        t[g] = " "
    out["benign_html_nbsp"] = "".join(t)

    # URL with zero-width break hints (CMS line-wrapping)
    out["benign_zwsp_url"] = cover.rstrip("\n") + " Source: https://​example.​org/​archive/​2024.\n"

    # whole Cyrillic words (not mixed-script)
    out["benign_cyrillic_quote"] = cover.rstrip("\n") + " In Russian it is called «Московский метрополитен».\n"
    return out


# ------------------------------------------------------------------ main
def sid(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="data/raw/text")
    ap.add_argument("--out", default="data/generated/text")
    ap.add_argument("--manifest", default="data/manifests/text_v1.jsonl")
    ap.add_argument("--private", default="data/private/text_payloads.private.jsonl")
    ap.add_argument("--seed", default="text-v1")
    ap.add_argument("--max-passages", type=int, default=2)
    args = ap.parse_args()

    raw = Path(args.raw)
    out = Path(args.out)
    (out / "samples").mkdir(parents=True, exist_ok=True)
    sources = [json.loads(l) for l in (raw / "sources.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    # 1. passages
    passages: dict[str, dict] = {}
    for src in sources:
        rng = random.Random(f"{args.seed}:passages:{src['host']}:{src['pageid']}")
        paras = clean_article((raw / src["path"]).read_text(encoding="utf-8"))
        for k, ps in enumerate(cut_passages(paras, src["lang"], args.max_passages, rng)):
            pid = f"{src['host']}:{src['pageid']}:p{k}"
            passages[pid] = {"src": src, "paras": ps, "group": f"wiki:{src['host']}:{src['pageid']}"}

    # 2. near-duplicate merge, 3. split per group
    groups = merge_near_duplicates({p: " ".join(v["paras"]) for p, v in passages.items()}, {p: v["group"] for p, v in passages.items()})
    for p, v in passages.items():
        v["group"] = groups[p]
        v["split"] = "test" if v["src"]["slice"] in HELD_OUT_SLICES else assign_split(v["group"], salt=args.seed)

    dict_a, dict_b = split_synonym_pairs(load_synonym_pairs())
    syn = {"synonym_dictA": SynonymEncoder(dict_a, "synonym_dictA"), "synonym_dictB": SynonymEncoder(dict_b, "synonym_dictB")}

    records: list[ManifestRecord] = []
    private: list[dict] = []
    skipped: Counter[str] = Counter()

    def emit(text: str, *, pid: str, v: dict, label: str, family: str, parent: str | None, history: list[str],
             slices: list[str], gen: str = "", gen_cfg: dict | None = None, net: int = 0, total: int = 0, units: int = 0, changed: int = 0,
             payload_hex: str | None = None) -> str:
        sample = sid(args.seed, pid, family, label, *slices)
        rel = f"samples/{sample}.txt"
        data = text.encode("utf-8")
        (out / rel).write_bytes(data)
        src = v["src"]
        records.append(ManifestRecord(
            sample_id=sample, source_group_id=v["group"], modality="text", path=rel, sha256=sha256_bytes(data),
            label=label, embedding_family=family, split=v["split"], payload_bits_net=net, payload_bits_total=total,
            carrier_units=units, changed_units=changed, parent_sample_id=parent, generator=gen, generator_config=gen_cfg or {},
            seed_group=None, history=history, language=src["lang"],
            domain="encyclopedia" if src["slice"] != "en_specialized" else "specialized",
            slices=[src["slice"], *slices],
            source=(f"{src['url']}?oldid={src['revid']}" if src.get("revid") else f"{src['dataset']} row {src['row_idx']} ({src['url']})"),
            license=src["license"],
            created_by=CREATED_BY,
        ))
        if payload_hex is not None:
            fmt = "bitstring" if family.startswith("synonym") else "hex"
            private.append({"sample_id": sample, "family": family, "payload": payload_hex, "payload_format": fmt, "embedded_bits": total})
        return sample

    for pid, v in sorted(passages.items()):
        sl = v["src"]["slice"]
        english = v["src"]["lang"] == "en"
        cover = render(v["paras"], wrap=english)
        hist = ["wiki_extract", "clean_v1", "passage_v1"] + (["wrap76"] if english else [])
        cover_id = emit(cover, pid=pid, v=v, label="cover", family="none", parent=None, history=hist, slices=[])
        if not english:
            continue
        rng = random.Random(f"{args.seed}:{pid}")

        # synonym stego (all slots filled with random bits; raw framing)
        for fam, enc in syn.items():
            if sl != "en_general" and fam == "synonym_dictB":
                continue
            cap = enc.capacity_bits(cover)
            if cap < 4:
                skipped[f"{fam}:low_capacity"] += 1
                continue
            bits = [rng.randint(0, 1) for _ in range(cap)]
            r = enc.encode_bits(cover, bits, framing="raw")
            if r.changed_units == 0:
                skipped[f"{fam}:no_change"] += 1
                continue
            payload_hex = "".join(map(str, bits))
            emit(r.text, pid=pid, v=v, label="stego", family=fam, parent=cover_id, history=hist + [f"embed:{fam}"],
                 slices=[], gen=f"{fam}@{enc.version}", gen_cfg=r.config, net=r.payload_bits_net, total=r.payload_bits_total,
                 units=cap, changed=r.changed_units, payload_hex=payload_hex)

        if sl != "en_general":
            continue

        # character-level stego families
        for fam in CHAR_FAMILIES:
            enc = get_encoder(fam)
            cap = enc.capacity_bits(cover)
            sizes = [n for n in PAYLOAD_SIZES if 16 + 8 * n <= cap]
            if not sizes:
                skipped[f"{fam}:low_capacity"] += 1
                continue
            n = rng.choice(sizes)
            payload = bytes(rng.randrange(256) for _ in range(n))
            try:
                r = enc.encode(cover, payload)
            except StegError as exc:
                skipped[f"{fam}:{type(exc).__name__}"] += 1
                continue
            emit(r.text, pid=pid, v=v, label="stego", family=fam, parent=cover_id, history=hist + [f"embed:{fam}"],
                 slices=[], gen=f"{fam}@{enc.version}", gen_cfg=r.config, net=r.payload_bits_net,
                 total=r.payload_bits_total, units=cap, changed=r.changed_units, payload_hex=payload.hex())

        # benign hard negatives derived from the same cover (same group/split)
        for name, text in benign_variants(cover, random.Random(f"{args.seed}:{pid}:benign")).items():
            emit(text, pid=pid, v=v, label="cover", family="none", parent=cover_id, history=hist + [f"template:{name}"],
                 slices=[name], gen="benign_template_v1")

    problems = validate_records(records, root=out)
    if problems:
        print("\n".join(problems[:30]))
        print(f"{len(problems)} manifest problems")
        return 1
    write_manifest(records, args.manifest)
    Path(args.private).parent.mkdir(parents=True, exist_ok=True)
    with open(args.private, "w", encoding="utf-8") as fh:
        for p in private:
            fh.write(json.dumps(p) + "\n")

    by = defaultdict(Counter)
    for r in records:
        by[r.split][r.embedding_family if r.label == "stego" else ("cover:" + (r.slices[1] if len(r.slices) > 1 else r.slices[0]))] += 1
    summary = {s: dict(sorted(c.items())) for s, c in sorted(by.items())}
    print(json.dumps({"samples": len(records), "passages": len(passages), "groups": len(set(groups.values())),
                      "skipped": dict(skipped), "by_split": summary}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

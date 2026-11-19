"""Download the benign text corpus (Wikipedia plain-text extracts).

    python experiments/text/fetch_corpus.py --out data/raw/text

Writes one UTF-8 file per article plus `sources.jsonl` (title, page id,
revision id, URL, language, slice, license). Raw text is kept OUTSIDE Git;
`sources.jsonl` records exact revisions so the corpus can be re-fetched.

Licence: Wikipedia text is CC BY-SA 4.0 -- attribute and share alike if any
excerpt is redistributed. Only the manifest (titles/revisions) is committed.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UA = "eece455-steg-text-corpus/0.1 (university course project; research use)"

# slice -> (wiki host, number of articles, minimum words, fixed titles or None for random)
PLAN: dict[str, tuple[str, int, int, list[str] | None]] = {
    "en_general": ("en.wikipedia.org", 360, 350, None),
    "en_simple": ("simple.wikipedia.org", 80, 250, None),  # language variation
    "en_specialized": ("en.wikipedia.org", 0, 300, [
        # medical
        "Myocardial infarction", "Pharmacokinetics", "Glomerulonephritis", "Anticoagulant", "Electroencephalography",
        "Sepsis", "Hypertrophic cardiomyopathy", "Immunoglobulin G", "Chronic obstructive pulmonary disease", "Pancreatitis",
        # legal
        "Habeas corpus", "Tort", "Estoppel", "Fiduciary", "Res judicata", "Mens rea", "Promissory estoppel",
        "Adverse possession", "Certiorari", "Injunction",
        # technical / scientific
        "Fast Fourier transform", "Public-key cryptography", "Kalman filter", "Eigenvalues and eigenvectors",
        "Transmission Control Protocol", "Convolutional neural network", "Elliptic-curve cryptography",
        "Superconductivity", "Polymerase chain reaction", "Navier–Stokes equations", "Bayesian inference",
        "Phase-locked loop", "Monad (functional programming)", "Hash function", "Quantum entanglement",
        # finance / economics
        "Collateralized debt obligation", "Black–Scholes model", "Quantitative easing", "Derivative (finance)", "Yield curve",
    ]),
    "fa": ("fa.wikipedia.org", 60, 200, None),  # Persian: orthographic ZWNJ
    "ar": ("ar.wikipedia.org", 60, 200, None),  # Arabic: RTL, possible tatweel, directional marks
    "hi": ("hi.wikipedia.org", 40, 150, None),  # Devanagari: ZWJ/ZWNJ conjunct control
    "fr": ("fr.wikipedia.org", 50, 250, None),  # NBSP / narrow NBSP typography
    "de": ("de.wikipedia.org", 40, 250, None),  # long compounds
    "ru": ("ru.wikipedia.org", 40, 250, None),  # Cyrillic with Latin terms (homoglyph control)
    "ja": ("ja.wikipedia.org", 30, 0, None),  # unspaced script
    "th": ("th.wikipedia.org", 30, 0, None),  # unspaced script, possible ZWSP
}


def api(host: str, **params: str) -> dict:
    params = {"format": "json", "formatversion": "2", **params}
    url = f"https://{host}/w/api.php?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(8):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if attempt == 7 or exc.code not in (429, 500, 502, 503, 504):
                raise
            wait = float(exc.headers.get("Retry-After") or 0) or min(120, 10 * 2**attempt)
            print(f"  {host}: HTTP {exc.code}, backing off {wait:.0f}s", flush=True)
            time.sleep(wait)
        except Exception:  # noqa: BLE001
            if attempt == 7:
                raise
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("unreachable")


def fetch_extract(host: str, title: str) -> dict | None:
    d = api(host, action="query", prop="extracts|revisions|info", explaintext="1", rvprop="ids", inprop="url", titles=title, redirects="1")
    pages = d.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing"):
        return None
    p = pages[0]
    return {
        "title": p["title"],
        "pageid": p["pageid"],
        "revid": p["revisions"][0]["revid"],
        "url": p.get("fullurl"),
        "text": p.get("extract", ""),
    }


def random_titles(host: str, n: int, min_bytes: int = 9000) -> list[str]:
    """Random main-namespace titles, pre-filtered by wikitext size to skip stubs."""
    d = api(host, action="query", generator="random", grnnamespace="0", grnlimit=str(min(n, 50)), prop="info")
    return [p["title"] for p in d.get("query", {}).get("pages", []) if p.get("length", 0) >= min_bytes]


HF_DATASET = "wikimedia/wikipedia"
HF_SNAPSHOT = "20231101"
HF_ROWS = "https://datasets-server.huggingface.co/rows"
HF_FILTER = "https://datasets-server.huggingface.co/filter"


def hf_get(url: str, **params: str) -> dict:
    full = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={"User-Agent": UA})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.load(resp)
        except Exception as exc:  # noqa: BLE001
            if attempt == 5:
                raise
            print(f"  datasets-server: {exc}; retrying", flush=True)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("unreachable")


def hf_config(host: str) -> str:
    sub = host.split(".")[0]
    return f"{HF_SNAPSHOT}.{sub}"


def fetch_hf_slice(sl: str, host: str, target: int, min_words: int, fixed: list[str] | None,
                   have: int, seen: set, rng_seed: str, delay: float):
    """Yield records from the frozen HF Wikipedia snapshot (random row offsets, or exact titles)."""
    import random

    lang = "en" if host.startswith("simple") else host.split(".")[0]
    cfg = hf_config(host)
    rng = random.Random(f"{rng_seed}:{sl}")
    if fixed:
        for title in fixed:
            if have >= target:
                return
            safe = title.replace("'", "''")
            try:
                d = hf_get(HF_FILTER, dataset=HF_DATASET, config=cfg, split="train", where=f"\"title\"='{safe}'", length="1")
            except Exception as exc:  # noqa: BLE001 - filter endpoint is unreliable; use --source wiki for titles
                print(f"[{sl}] title lookup failed for {title!r}: {exc}", flush=True)
                continue
            finally:
                time.sleep(delay)
            for r in d.get("rows", []):
                row = r["row"]
                if row["id"] not in seen and n_words(row["text"], lang) >= min_words:
                    have += 1
                    yield lang, cfg, r["row_idx"], row
        return
    total = hf_get(HF_ROWS, dataset=HF_DATASET, config=cfg, split="train", offset="0", length="1")["num_rows_total"]
    tries = 0
    while have < target and tries < 60:
        tries += 1
        off = rng.randrange(0, max(1, total - 100))
        d = hf_get(HF_ROWS, dataset=HF_DATASET, config=cfg, split="train", offset=str(off), length="100")
        time.sleep(delay)
        rows = d.get("rows", [])
        rng.shuffle(rows)
        taken = 0
        for r in rows:
            row = r["row"]
            if have >= target or taken >= 10:  # at most 10 per block to spread over the dump
                break
            if row["id"] in seen or n_words(row["text"], lang) < min_words:
                continue
            seen.add(row["id"])
            have += 1
            taken += 1
            yield lang, cfg, r["row_idx"], row


def n_words(text: str, lang: str) -> int:
    return len(text.split()) if lang not in ("ja", "th") else len(text) // 4


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/raw/text")
    ap.add_argument("--slices", nargs="*", default=list(PLAN))
    ap.add_argument("--scale", type=float, default=1.0, help="multiply random article counts")
    ap.add_argument("--delay", type=float, default=0.1)
    ap.add_argument("--workers", type=int, default=2, help="parallel slices (wiki source only)")
    ap.add_argument("--source", choices=["hf", "wiki"], default="hf",
                    help="hf = frozen 20231101 Wikipedia dump via Hugging Face datasets-server (default, reproducible); "
                         "wiki = live MediaWiki API (rate-limited; keep --workers low)")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    src_path = out / "sources.jsonl"
    existing = set()
    if src_path.exists():
        for line in src_path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            existing.add((r["slice"], str(r["pageid"])))

    if args.source == "hf":
        seen_ids = {str(p) for _, p in existing}
        with open(src_path, "a", encoding="utf-8") as src:
            for sl in args.slices:
                host, count, min_words, fixed = PLAN[sl]
                have = sum(1 for s, _ in existing if s == sl)
                target = len(fixed) if fixed else int(count * args.scale)
                for lang, cfg, row_idx, row in fetch_hf_slice(sl, host, target, min_words, fixed, have, seen_ids, "corpus-v1", args.delay):
                    rel = Path(sl) / f"{row['id']}.txt"
                    (out / rel).parent.mkdir(parents=True, exist_ok=True)
                    (out / rel).write_bytes(row["text"].encode("utf-8"))
                    rec = {
                        "slice": sl, "lang": lang, "host": host, "title": row["title"], "pageid": str(row["id"]),
                        "revid": None, "url": row["url"], "path": rel.as_posix(), "dataset": f"{HF_DATASET}:{cfg}",
                        "row_idx": row_idx, "license": "CC BY-SA 4.0", "fetched": time.strftime("%Y-%m-%d"),
                    }
                    src.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    src.flush()
                    existing.add((sl, str(row["id"])))
                    have += 1
                print(f"[{sl}] {have}/{target} articles", flush=True)
        return 0

    lock = threading.Lock()
    with open(src_path, "a", encoding="utf-8") as src:

        def run(sl: str) -> None:
            host, count, min_words, fixed = PLAN[sl]
            lang = host.split(".")[0]
            lang = "en" if lang == "simple" else lang
            with lock:
                have = sum(1 for s, _ in existing if s == sl)
            target = len(fixed) if fixed else int(count * args.scale)
            queue = list(fixed) if fixed else []
            tries = 0
            min_bytes = 9000 if lang == "en" and sl != "en_simple" else 4000
            while have < target and tries < target * 8:
                if not queue:
                    if fixed:
                        break
                    try:
                        queue = random_titles(host, 50, min_bytes)
                    except Exception as exc:  # noqa: BLE001
                        print(f"[{sl}] random list failed: {exc}", flush=True)
                        time.sleep(30)
                    time.sleep(args.delay)
                    continue
                title = queue.pop()
                tries += 1
                try:
                    page = fetch_extract(host, title)
                except Exception as exc:  # noqa: BLE001
                    print(f"[{sl}] skip {title!r}: {exc}")
                    continue
                time.sleep(args.delay)
                if not page or n_words(page["text"], lang) < min_words:
                    continue
                rel = Path(sl) / f"{page['pageid']}.txt"
                rec = {
                    "slice": sl, "lang": lang, "host": host, "title": page["title"], "pageid": page["pageid"],
                    "revid": page["revid"], "url": page["url"], "path": rel.as_posix(),
                    "license": "CC BY-SA 4.0", "fetched": time.strftime("%Y-%m-%d"),
                }
                with lock:
                    if (sl, page["pageid"]) in existing:
                        continue
                    (out / rel).parent.mkdir(parents=True, exist_ok=True)
                    (out / rel).write_bytes(page["text"].encode("utf-8"))
                    src.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    src.flush()
                    existing.add((sl, page["pageid"]))
                have += 1
            print(f"[{sl}] {have}/{target} articles", flush=True)

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(run, args.slices))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

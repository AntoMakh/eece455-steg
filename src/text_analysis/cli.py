"""Standalone command for text steganalysis.

    python -m text_analysis analyze FILE [--json] [--model PATH] [--config configs/text_analysis.json]
    python -m text_analysis inspect FILE            # character inventory only
    python -m text_analysis embed   COVER OUT --family F --payload-hex HEX   (controlled generator)
    python -m text_analysis extract FILE --family F [--framing raw --n-bits N]

`analyze` never runs a decoder; `extract` is a separate, explicit operation for
a *known* rule and says nothing about whether text is suspicious.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from common.errors import StegError, UnsupportedInput

from .analyze import TextAnalysisConfig, analyze_text, load_config
from .char_detector import CharDetectorConfig
from .encoders import FAMILIES, get_encoder
from .evidence import TextEvidence
from .inspector import inspect_text


def _utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass


def _load_config(args: argparse.Namespace) -> TextAnalysisConfig:
    # --config given -> must exist; otherwise the repository's validated config.
    cfg = load_config(args.config, encoding=args.encoding)
    if args.char_threshold is not None:
        cfg.char = CharDetectorConfig(threshold=args.char_threshold)
    if args.model:
        cfg.linguistic_model_path = args.model
    if args.no_linguistic:
        cfg.run_linguistic = False
    return cfg


def _print_human(res: dict, path: str) -> None:
    print(f"File: {path}")
    inp = res["details"]["input"]
    print(f"  {inp['bytes']} bytes, encoding {inp['encoding']}, sha256 {inp['sha256'][:16]}...")
    print(f"Overall: {res['decision'].upper()}  (score {res['score']} / threshold {res['threshold']}; {res['score_semantics']})")
    for name, p in res["details"]["paths"].items():
        print(f"\n[{name} path] {p['decision']}  score={p['score']} threshold={p['threshold']}  ({p['detector_id']} v{p['detector_version']})")
        for e in p["evidence"]:
            mark = "+" if e["weight"] > 0 else " "
            loc = e.get("location") or {}
            where = f"  @line {loc['line']} col {loc['col']}: {loc.get('context', '')}" if "line" in loc else ""
            print(f"   {mark} [{e['kind']}] {e['message']}{where}")
    if res["warnings"]:
        print("\nWarnings:")
        for w in res["warnings"]:
            print(f"  - {w}")


def cmd_analyze(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    ev = TextEvidence.from_file(args.file, encoding=args.encoding)
    res = analyze_text(ev, cfg).to_dict()
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _print_human(res, args.file)
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    ev = TextEvidence.from_file(args.file, encoding=args.encoding)
    print(json.dumps(inspect_text(ev).to_dict(max_specials=args.max_specials), ensure_ascii=False, indent=2))
    return 0


def cmd_embed(args: argparse.Namespace) -> int:
    enc = get_encoder(args.family)
    cover = TextEvidence.from_file(args.cover, encoding=args.encoding).text
    try:
        payload = bytes.fromhex(args.payload_hex)
    except ValueError as exc:
        raise UnsupportedInput(f"--payload-hex is not valid hexadecimal: {exc}") from exc
    res = enc.encode(cover, payload, framing=args.framing)
    Path(args.out).write_bytes(res.text.encode("utf-8"))
    meta = {k: v for k, v in res.__dict__.items() if k != "text"}
    print(json.dumps(meta, indent=2))
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    enc = get_encoder(args.family)
    text = TextEvidence.from_file(args.file, encoding=args.encoding).text
    payload = enc.decode(text, framing=args.framing, n_bits=args.n_bits)
    print(json.dumps({"family": args.family, "payload_hex": payload.hex(), "bytes": len(payload)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    _utf8_stdout()
    ap = argparse.ArgumentParser(prog="python -m text_analysis", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--encoding", default="utf-8", help="explicit input encoding (default utf-8; no silent fallback)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", help="score a raw text file (character + linguistic paths)")
    a.add_argument("file")
    a.add_argument("--json", action="store_true")
    a.add_argument("--model", help="path to a trained linguistic model (.joblib)")
    a.add_argument("--config", help="JSON with char_threshold / linguistic_model_path")
    a.add_argument("--char-threshold", type=float)
    a.add_argument("--no-linguistic", action="store_true")
    a.set_defaults(func=cmd_analyze)

    i = sub.add_parser("inspect", help="dump the character inventory as JSON")
    i.add_argument("file")
    i.add_argument("--max-specials", type=int, default=200)
    i.set_defaults(func=cmd_inspect)

    e = sub.add_parser("embed", help="controlled generator: embed a payload with a known rule")
    e.add_argument("cover")
    e.add_argument("out")
    e.add_argument("--family", required=True, choices=sorted(FAMILIES))
    e.add_argument("--payload-hex", required=True)
    e.add_argument("--framing", choices=["compact", "raw"])
    e.set_defaults(func=cmd_embed)

    x = sub.add_parser("extract", help="extract a payload for a KNOWN rule (separate from detection)")
    x.add_argument("file")
    x.add_argument("--family", required=True, choices=sorted(FAMILIES))
    x.add_argument("--framing", choices=["compact", "raw"])
    x.add_argument("--n-bits", type=int)
    x.set_defaults(func=cmd_extract)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except StegError as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:  # e.g. unwritable output path
        print(f"error: UnsupportedInput: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

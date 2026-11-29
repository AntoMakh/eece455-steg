"""Evaluate frozen LSB detectors on PNGs exported by Lackrypt's browser Sender."""

import argparse
import base64
from contextlib import contextmanager
import csv
import hashlib
from http.server import ThreadingHTTPServer
from importlib.metadata import version
from itertools import chain
import json
import math
from pathlib import Path
import runpy
import secrets
import tempfile
from threading import Thread

import numpy as np

from common.errors import UnsupportedInput
from common.manifest import sha256_bytes, sha256_file
from relay_accounts import AccountStore

from .benchmark_lsb import (
    PAYLOAD_BYTES, _audit_covers, _blind_scores, _cover_rows, _load_cover, _split_results, _validation_threshold,
)
from .detector import DEFAULT_MODEL, ImageAnalysisConfig, _browser_header, read_image, score_model
from .evaluate_lsb import REGIONAL_DETECTORS, _metrics
from .local_lsb import (
    DISTANT_REFERENCE_END, DISTANT_REFERENCE_START, WINDOW_PIXELS,
    distant_reference_statistic, extract_local_features, local_statistic,
)

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "experiments" / "results"
REFERENCE = RESULTS / "lsb_bsds500_regional.json"
REGIONAL_MODEL = RESULTS / "lsb_regional_logistic.json"
HEADER_BYTES = 21
GCM_TAG_BYTES = 16
DISTANT_REFERENCE = "distant_reference_statistic"


def _audited_inputs(covers_csv, exclusion_csvs, calibration_csv=None):
    candidates = list(_cover_rows(covers_csv))
    development = list(_cover_rows(calibration_csv)) if calibration_csv else []
    exclusions = [*development, *chain.from_iterable(_cover_rows(path) for path in exclusion_csvs)]
    groups = {group for _, group in candidates}
    if not groups:
        raise ValueError(f"{covers_csv}: supply at least one test cover.")
    if groups.intersection(group for _, group in exclusions):
        raise ValueError("Test and excluded covers share a source group.")
    audited, duplicates = _audit_covers(chain(candidates, exclusions))
    covers = [cover for cover in audited if cover.source_group_id in groups]
    development_groups = {group for _, group in development}
    calibration = [cover for cover in audited if cover.split == "val" and cover.source_group_id in development_groups]
    if calibration_csv and not calibration:
        raise ValueError(f"{calibration_csv}: no covers assigned to validation by the grouped split.")
    return covers, calibration, {
        "test_source_groups": len(groups),
        "test_exact_duplicates_omitted": len(candidates) - len(covers),
        "excluded_source_groups": len({group for _, group in exclusions}),
        "excluded_covers_audited": len(audited) - len(covers),
        "exact_duplicates_across_audited_inputs": duplicates,
        "test_pixel_fingerprint": _fingerprint(covers),
        "excluded_pixel_fingerprint": _fingerprint(cover for cover in audited if cover.source_group_id not in groups),
    }


def _fingerprint(covers):
    identities = (f"{cover.source_group_id}\t{cover.pixel_sha256}" for cover in covers)
    return sha256_bytes("\n".join(identities).encode("utf-8"))


def _frozen_settings():
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    artifact = json.loads(REGIONAL_MODEL.read_text(encoding="utf-8"))
    hashes = {
        "reference_report": sha256_file(REFERENCE),
        "bundled_model": sha256_file(DEFAULT_MODEL),
        "regional_model": sha256_file(REGIONAL_MODEL),
        "sender_html": sha256_file(ROOT / "web" / "index.html"),
    }
    if hashes["bundled_model"] != reference["bundled_model_sha256"]:
        raise ValueError("The bundled model differs from the one in the frozen study.")
    thresholds = {name: reference["detectors"][name]["threshold"] for name in REGIONAL_DETECTORS}
    regional_reference = reference["detectors"]["regional_logistic"]
    if (not all(math.isfinite(value) for value in thresholds.values())
            or artifact["threshold"] != regional_reference["threshold"]
            or artifact["held_out_metrics"] != regional_reference["test"]):
        raise ValueError("The regional model and frozen reference do not match.")
    return thresholds, hashes, reference


@contextmanager
def _local_sender(database):
    handler = runpy.run_path(str(ROOT / "web" / "server.py"))["RelayHandler"]

    class BenchmarkHandler(handler):
        accounts = AccountStore(database)

        def log_message(self, format, *args):
            pass

    token, session = BenchmarkHandler.accounts.register("benchmark", secrets.token_urlsafe(24), "LSB benchmark")
    BenchmarkHandler.accounts.set_progress(session["user"]["id"], {"course_passed": True})
    with ThreadingHTTPServer(("127.0.0.1", 0), BenchmarkHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", token
        finally:
            server.shutdown()
            thread.join()


def _browser_cover(page, cover, browser_error):
    try:
        page.locator("#carrier-file").set_input_files(str(cover.path.resolve()))
        page.wait_for_function("hide.png && !get('hide-fields').disabled", timeout=10_000)
        return base64.b64decode(page.evaluate("encodePng(hide.png)"), validate=True)
    except browser_error as error:
        raise ValueError(f"{cover.path}: the Sender could not load the cover.") from error


def _browser_exports(page, cover, browser_error):
    yield 0, _browser_cover(page, cover, browser_error)
    for size in PAYLOAD_BYTES:
        yield size, _browser_export(page, cover, browser_error, benchmark_message(cover, size))


def benchmark_message(cover, size):
    seed = f"lackrypt-sender-benchmark-v1:{cover.pixel_sha256}:{size}".encode("ascii")
    return hashlib.shake_256(seed).hexdigest((size + 1) // 2)[:size]


def _browser_export(page, cover, browser_error, message):
    try:
        page.locator("#message").fill(message)
        page.locator("#hide-submit").click()
        page.wait_for_function(
            "!get('hide-result').hidden && !get('hide-fields').disabled", timeout=10_000
        )
        encoded = page.evaluate(
            """async expected => {
                const response = await fetch(get("download").href);
                const png = await response.blob();
                const canvas = await loadPng(new File([png], "stego.png", {type: "image/png"}));
                const recovered = await RelayCodec.recover(pixelsOf(canvas).data, get("created-key").value);
                if (recovered !== expected) throw new Error("The exported PNG failed recovery.");
                return encodePng(png);
            }""",
            message,
        )
    except browser_error as error:
        status = page.locator("#hide-status").inner_text(timeout=2_000)
        raise ValueError(f"{cover.path}: Sender export or recovery failed at {len(message)} bytes. {status}") from error
    return base64.b64decode(encoded, validate=True)


def _opaque_png_rgb(raw, expected_shape):
    rgba, image_format = read_image(raw)
    if image_format != "PNG" or not np.all(rgba[:, :, 3] == 255) or rgba[:, :, :3].shape != expected_shape:
        raise ValueError("Sender output must be an opaque PNG with the original dimensions.")
    return np.ascontiguousarray(rgba[:, :, :3])


def _inspect_png(raw, expected_shape, plaintext_size, regional_config, include_distant_reference=False):
    rgb = _opaque_png_rgb(raw, expected_shape)
    embedded_bytes = plaintext_size + HEADER_BYTES + GCM_TAG_BYTES if plaintext_size else 0
    if rgb.size < embedded_bytes * 8:
        raise ValueError("Sender output cannot hold the declared payload.")
    features = extract_local_features(rgb)
    regional = score_model(features, regional_config, rgb.shape)
    if not regional["available"]:
        raise ValueError(regional["warning"])
    blind_scores = {
        **_blind_scores(rgb),
        "regional_statistic": local_statistic(features),
        "regional_logistic": regional["score"],
    }
    if include_distant_reference:
        blind_scores[DISTANT_REFERENCE] = distant_reference_statistic(rgb, features)
    if not all(math.isfinite(score) for score in blind_scores.values()):
        raise ValueError("Blind detectors must return finite scores.")

    framing = _browser_header(rgb, np.ones(rgb.shape[:2], dtype=bool))
    if plaintext_size and framing and framing["payload_bytes"] + HEADER_BYTES != embedded_bytes:
        raise ValueError("The exported frame length differs from the expected embedded length.")
    return {
        "png_sha256": sha256_bytes(raw),
        "plaintext_bytes": plaintext_size,
        "embedded_bytes": embedded_bytes,
        "embedded_bits_per_pixel": embedded_bytes * 8 / (rgb.shape[0] * rgb.shape[1]),
        "browser_format_match": framing is not None,
        "blind_scores": blind_scores,
    }


@contextmanager
def _sender_page(database, browser_executable):
    try:
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ImportError as error:
        raise ValueError('Install the browser-benchmark extra to run the Sender benchmark.') from error

    with _local_sender(database) as (url, token), sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=browser_executable)
        except BrowserError as error:
            raise ValueError("Start Chromium with 'python -m playwright install chromium' or --browser-executable.") from error
        try:
            context = browser.new_context(service_workers="block")
            context.route("**/*", lambda route: route.continue_()
                          if route.request.url.startswith(url + "/") else route.abort())
            context.add_cookies([{"name": "lackrypt_session", "value": token, "url": url, "httpOnly": True}])
            page = context.new_page()
            page.emulate_media(reduced_motion="reduce")
            page.goto(url + "/app#sender")
            page.wait_for_function("document.body.dataset.auth === 'ready'")
            page.locator("#hide-method").select_option("lsb")
            yield page, BrowserError, browser.version
        finally:
            browser.close()


def _run_browser(covers, calibration_covers, detectors, stage, browser_executable):
    known = {size: [] for size in (0, *PAYLOAD_BYTES)}
    blind = {name: {size: [] for size in known} for name in detectors}
    calibration = {name: [] for name in detectors}
    config = ImageAnalysisConfig(model_path=str(REGIONAL_MODEL))
    with _sender_page(stage.parent / "accounts.sqlite3", browser_executable) as (page, browser_error, browser_version):
        for cover in calibration_covers:
            raw = _browser_cover(page, cover, browser_error)
            sample = _inspect_png(raw, _load_cover(cover).shape, 0, config, include_distant_reference=True)
            for name, score in sample["blind_scores"].items():
                calibration[name].append(score)
        if calibration_covers:
            print(f"Scored {len(calibration_covers)} clean validation covers for calibration.", flush=True)
        with (stage / "samples.jsonl").open("w", encoding="utf-8") as stream:
            for index, cover in enumerate(covers, start=1):
                original = _load_cover(cover)
                for size, raw in _browser_exports(page, cover, browser_error):
                    sample = _inspect_png(
                        raw, original.shape, size, config, include_distant_reference=bool(calibration_covers)
                    )
                    known[size].append(sample["browser_format_match"])
                    for name, score in sample["blind_scores"].items():
                        blind[name][size].append(score)
                    sample.update(source_group_id=cover.source_group_id, cover_pixel_sha256=cover.pixel_sha256)
                    stream.write(json.dumps(sample, allow_nan=False) + "\n")
                if index % 20 == 0 or index == len(covers):
                    print(f"Verified Sender recovery for {index}/{len(covers)} covers.", flush=True)
    return known, blind, calibration, browser_version


def run_benchmark(covers_csv, exclusion_csvs, output_dir, browser_executable=None, calibration_csv=None):
    if output_dir.exists() or output_dir.is_symlink():
        raise ValueError(f"{output_dir}: choose a new output directory.")
    covers, calibration_covers, audit = _audited_inputs(covers_csv, exclusion_csvs, calibration_csv)
    thresholds, hashes, reference = _frozen_settings()
    detectors = dict(REGIONAL_DETECTORS)
    if calibration_covers:
        detectors[DISTANT_REFERENCE] = (
            "Regional statistic with distant reference",
            "Maximum standardized disagreement contrast using a later reference for the largest window",
        )
    audit["matches_prior_berkeley_test_pixels"] = (
        audit["test_pixel_fingerprint"] == reference["input_fingerprints"]["test"]
    )
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sender-lsb-", dir=output_dir.parent) as temp:
        stage = Path(temp) / "run"
        stage.mkdir()
        known, blind, calibration_scores, browser_version = _run_browser(
            covers, calibration_covers, detectors, stage, browser_executable
        )
        if _frozen_settings()[1] != hashes:
            raise ValueError("The Sender or frozen detector artifacts changed during the run.")
        if calibration_covers:
            thresholds = {name: _validation_threshold(scores) for name, scores in calibration_scores.items()}
        report = {
            "schema": "image-analysis.browser-sender-lsb.v1",
            "plaintext_bytes": list(PAYLOAD_BYTES),
            "embedded_bytes": [size + HEADER_BYTES + GCM_TAG_BYTES for size in PAYLOAD_BYTES],
            "header_bytes": HEADER_BYTES,
            "aes_gcm_tag_bytes": GCM_TAG_BYTES,
            "source_audit": audit,
            "artifact_sha256": hashes,
            "threshold_source": "browser-normalized validation covers" if calibration_covers else REFERENCE.name,
            "target_validation_false_positive_rate": reference["validation_target_false_positive_rate"],
            "browser_version": browser_version,
            "versions": {name: version(name) for name in ("numpy", "Pillow", "playwright", "scikit-learn")},
            "recovery_verified_exports": len(covers) * len(PAYLOAD_BYTES),
            "known_format": {
                "label": "Lackrypt browser LSB header match",
                "check": "Magic, version, and bounded length in image pixels",
                **_split_results(known, 1),
            },
            "blind_detectors": {
                name: {
                    "label": label,
                    "score_semantics": semantics,
                    "threshold": thresholds[name],
                    **_metrics(blind[name], thresholds[name]),
                }
                for name, (label, semantics) in detectors.items()
            },
        }
        if calibration_covers:
            report["calibration"] = {
                "covers": len(calibration_covers),
                "source_groups": len({cover.source_group_id for cover in calibration_covers}),
                "input_fingerprint": _fingerprint(calibration_covers),
                "distant_reference_pixels": [DISTANT_REFERENCE_START, DISTANT_REFERENCE_END],
                "distant_reference_window_pixels": WINDOW_PIXELS[-1],
                "false_positives": {
                    name: sum(score >= thresholds[name] for score in scores)
                    for name, scores in calibration_scores.items()
                },
            }
            (stage / "calibration_scores.json").write_text(
                json.dumps(calibration_scores, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
        (stage / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if output_dir.exists() or output_dir.is_symlink():
            raise ValueError(f"{output_dir}: this output directory appeared during evaluation.")
        stage.rename(output_dir)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--covers", type=Path, required=True, help="Grouped test cover CSV")
    parser.add_argument(
        "--exclude-covers", type=Path, action="append", default=[], help="Grouped CSV to audit for overlap (repeatable)"
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="New output directory")
    parser.add_argument("--browser-executable", help="Path to a Chromium-based browser")
    parser.add_argument(
        "--calibration-covers", type=Path,
        help="Grouped development CSV. Score the distant reference detector and set all cutoffs on validation covers.",
    )
    args = parser.parse_args(argv)
    try:
        report = run_benchmark(
            args.covers, args.exclude_covers, args.output_dir, args.browser_executable, args.calibration_covers
        )
    except (OSError, ValueError, UnsupportedInput, csv.Error) as error:
        parser.error(str(error))
    print(f"Verified {report['recovery_verified_exports']} Sender exports. Results: {args.output_dir / 'results.json'}")


if __name__ == "__main__":
    main()

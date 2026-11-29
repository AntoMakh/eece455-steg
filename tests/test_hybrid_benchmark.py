import copy
import base64
import csv
import json

import numpy as np
import pytest

from diffusion_channel import lsb_pipeline, noise_stego
from image_analysis.benchmark_hybrid import CANDIDATE, REFERENCE, audit_holdout, promotion, summarize
from image_analysis.benchmark_lsb import Cover, _pixel_hash
from image_analysis.benchmark_sender import GCM_TAG_BYTES, HEADER_BYTES
from image_analysis.experiment_store import ExperimentStore
from image_analysis.evaluate_methods import OPTIONAL_ADAPTERS
from image_analysis.registry import SETTINGS
from common.manifest import sha256_file, validate_records
from image_stego.framing import FRAME_HEADER_SIZE


def test_hybrid_and_sender_control_have_identical_footprints():
    assert (lsb_pipeline.PAYLOAD_BYTES + FRAME_HEADER_SIZE) * 8 == 24672
    assert (3047 + HEADER_BYTES + GCM_TAG_BYTES) * 8 == 24672
    adapter = OPTIONAL_ADAPTERS["diffusion_lsb"]
    assert adapter.footprint((91, 91, 3), 16) == (24672, 91 * 91 * 3)
    assert adapter.capacity(np.zeros((90, 90, 3), np.uint8)) == 0
    assert adapter.capacity(np.zeros((91, 91, 3), np.uint8)) == 23


def test_promotion_checks_false_alarms_and_each_payload_regression():
    reference = {"cover": {"rate": .015, "scored": 200, "total": 200},
                 "lsb_64": {"rate": .70, "scored": 200, "total": 200},
                 "lsb_512": {"rate": .85, "scored": 200, "total": 200},
                 "lsb_8192": {"rate": .95, "scored": 200, "total": 200}}
    candidate = copy.deepcopy(reference)
    candidate["lsb_64"]["rate"] = .75
    fresh = {REFERENCE: reference, CANDIDATE: candidate}
    clic = {CANDIDATE: {"cover": {"rate": .04}}}
    assert promotion(fresh, clic)["passed"]
    for condition, rate in (("cover", .051), ("lsb_64", .74), ("lsb_512", .829), ("lsb_8192", .929)):
        changed = copy.deepcopy(fresh)
        changed[CANDIDATE][condition]["rate"] = rate
        assert not promotion(changed, clic)["passed"]
    assert not promotion(fresh, {CANDIDATE: {"cover": {"rate": .06}}})["passed"]


def test_checkpoint_reuses_verified_png_and_rejects_tampering(tmp_path):
    config = {"detector_settings_sha256": sha256_file(SETTINGS)}
    store = ExperimentStore(tmp_path / "run", config)
    rgb = np.full((160, 160, 3), 128, np.uint8)
    cover = Cover(tmp_path / "source.png", "photo-1", "a" * 64, "test")
    png = noise_stego.encode_png(rgb)
    row = store.save(cover, "unit-photo", "cover", 0, "none", png, rgb, 0)
    assert store.read("photo-1", "cover") == row
    _, records = store.manifest()
    assert validate_records(records, store.directory) == []
    assert "key" not in json.dumps(row)
    (store.directory / row["record"]["path"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Invalid cached"):
        store.read("photo-1", "cover")
    with pytest.raises(ValueError, match="configuration changed"):
        ExperimentStore(store.directory, {**config, "changed": True})


def test_holdout_audit_checks_prior_pixels_and_source_groups(tmp_path):
    def manifest(name, pixels, group):
        path = tmp_path / f"{name}.png"
        path.write_bytes(noise_stego.encode_png(pixels))
        table = tmp_path / f"{name}.csv"
        with table.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("path", "source_group_id"))
            writer.writerow((path.name, group))
        return table

    rng = np.random.default_rng(459)
    old = rng.integers(0, 256, (160, 160, 3), np.uint8)
    prior = manifest("prior", old, "prior-group")
    duplicate = manifest("duplicate", old, "fresh-group")
    with pytest.raises(ValueError, match="previously used or near-duplicate"):
        audit_holdout(duplicate, [prior])
    new = rng.integers(0, 256, (160, 160, 3), np.uint8)
    shared_group = manifest("shared", new, "prior-group")
    with pytest.raises(ValueError, match="source groups overlap"):
        audit_holdout(shared_group, [prior])
    fresh = manifest("fresh", new, "new-group")
    covers, audit = audit_holdout(fresh, [prior])
    assert len(covers) == audit["source_groups"] == 1


def test_optional_adapter_verifies_both_transport_and_inner_message(tmp_path, monkeypatch):
    from test_diffusion_noise_stego import analytic_model

    model = analytic_model()
    monkeypatch.setattr(noise_stego, "_pretrained_model", lambda: model)
    rgb = np.full((160, 160, 3), 128, np.uint8)
    png = noise_stego.encode_png(rgb)
    path = tmp_path / "photo.png"
    path.write_bytes(png)
    cover = Cover(path, "adapter-photo", _pixel_hash(rgb), "test")
    exported = OPTIONAL_ADAPTERS["diffusion_lsb"].export(None, cover, base64.b64encode(png).decode(), "hello")
    from image_analysis.benchmark_sender import _opaque_png_rgb

    decoded = _opaque_png_rgb(exported.png, rgb.shape)
    assert lsb_pipeline.reveal_message(decoded, bytes.fromhex(exported.recovery_key), model=model) == b"hello"
    assert exported.timings["inner_message_verified"]
    assert len(exported.timings["native_sha256"]) == 64


def test_failed_generation_is_counted_without_a_false_detection_rate():
    result = summarize([], {"detector": 1.0}, {"diffusion_lsb_16": 200})
    assert result["detector"]["diffusion_lsb_16"]["attempted"] == 200
    assert result["detector"]["diffusion_lsb_16"]["scored"] == 0
    assert result["detector"]["diffusion_lsb_16"]["rate"] is None

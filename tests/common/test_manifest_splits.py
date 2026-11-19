from common.manifest import ManifestRecord, read_manifest, sha256_bytes, validate_records, write_manifest
from common.splits import assign_split, check_group_leakage, merge_near_duplicates


def rec(**kw):
    base = dict(
        sample_id="s1", source_group_id="g1", modality="text", path="samples/a1.txt",
        sha256=sha256_bytes(b"x"), label="cover", embedding_family="none", split="train",
    )
    base.update(kw)
    return ManifestRecord(**base)


def test_split_is_deterministic_and_roughly_proportional():
    splits = [assign_split(f"g{i}") for i in range(3000)]
    assert splits == [assign_split(f"g{i}") for i in range(3000)]
    frac = splits.count("train") / len(splits)
    assert 0.66 < frac < 0.74


def test_valid_manifest_round_trip(tmp_path):
    recs = [rec(), rec(sample_id="s2", path="samples/b2.txt", label="stego", embedding_family="homoglyph",
                       payload_bits_net=8, payload_bits_total=24, parent_sample_id="s1")]
    assert validate_records(recs) == []
    write_manifest(recs, tmp_path / "m.jsonl")
    assert [r.sample_id for r in read_manifest(tmp_path / "m.jsonl")] == ["s1", "s2"]


def test_group_leakage_and_parent_split_are_caught():
    recs = [rec(), rec(sample_id="s2", path="samples/b2.txt", split="test", label="stego",
                       embedding_family="homoglyph", parent_sample_id="s1")]
    problems = validate_records(recs)
    assert any("appears in both" in p for p in problems)
    assert any("parent is in split" in p for p in problems)
    assert check_group_leakage({"s1": "g1", "s2": "g1"}, {"s1": "train", "s2": "test"}) == ["g1"]


def test_label_leak_and_secret_fields_are_caught():
    problems = validate_records([rec(path="samples/stego_001.txt", label="stego", embedding_family="x",
                                     generator_config={"secret_message": "hi"})])
    assert any("leaks label" in p for p in problems)
    assert any("looks secret" in p for p in problems)


def test_near_duplicates_are_merged():
    a = "the quick brown fox jumps over the lazy dog near the river bank today " * 3
    groups = merge_near_duplicates({"x": a, "y": a + " extra", "z": "completely different text " * 5},
                                   {"x": "g1", "y": "g2", "z": "g3"})
    assert groups["x"] == groups["y"] != groups["z"]

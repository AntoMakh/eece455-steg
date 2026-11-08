import json

from text_analysis import TextAnalysisConfig, analyze_text
from text_analysis.cli import main


def test_analyze_text_without_model_runs_char_path_only():
    res = analyze_text("Plain text with nothing hidden.\n".encode(), TextAnalysisConfig(linguistic_model_path="does/not/exist.joblib"))
    assert res.modality == "text"
    assert res.details["paths"]["linguistic"]["decision"] == "not_applicable"
    assert res.details["paths"]["character"]["decision"] == "no_evidence"
    assert res.decision == "no_evidence"
    assert not res.calibrated


def test_cli_analyze_json_and_extract_are_separate(tmp_path, capsys):
    cover = tmp_path / "cover.txt"
    cover.write_bytes("Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega.\n".encode())
    stego = tmp_path / "out.txt"
    assert main(["embed", str(cover), str(stego), "--family", "zero_width_binary", "--payload-hex", "cafe"]) == 0
    capsys.readouterr()

    assert main(["analyze", str(stego), "--json", "--no-linguistic"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["details"]["paths"]["character"]["decision"] == "suspicious"
    assert "payload" not in json.dumps(res).lower()  # analysis never extracts

    assert main(["extract", str(stego), "--family", "zero_width_binary"]) == 0
    assert json.loads(capsys.readouterr().out)["payload_hex"] == "cafe"

    assert main(["extract", str(cover), "--family", "zero_width_binary"]) == 2  # typed failure, not garbage


def test_cli_rejects_wrong_encoding(tmp_path, capsys):
    f = tmp_path / "latin1.txt"
    f.write_bytes("caf\xe9".encode("latin-1"))
    assert main(["analyze", str(f), "--no-linguistic"]) == 2
    assert "UnsupportedInput" in capsys.readouterr().err
    assert main(["--encoding", "latin-1", "analyze", str(f), "--no-linguistic"]) == 0

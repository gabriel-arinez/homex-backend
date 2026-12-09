"""Declared derivatives must not become an invisible ASR fallback."""

import json
import wave

import pytest

from scripts.evaluation import prepare_service_inputs as preparation


@pytest.fixture(autouse=True)
def catalogo_estructural():
    pass


@pytest.fixture(autouse=True)
def transiciones_pedido():
    pass


def source(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "manifest.csv").write_text(
        "id,ruta_guion,ruta_wav,ruta_aac\ncase,script.txt,case.wav,case.aac\n"
    )
    (root / "script.txt").write_text("A reference, not verified speech")
    (root / "case.aac").write_bytes(b"original acoustic bytes")
    with wave.open(str(root / "case.wav"), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0\0" * 160)
    spec = {
        "manifest": str(root / "manifest.csv"),
        "script_root": str(root),
        "audio_root": str(root),
        "audio_field": "ruta_wav",
        "original_root": str(root),
        "original_field": "ruta_aac",
    }
    return root, spec


def test_copy_preserves_originals_and_identity_without_inventing_capture(tmp_path):
    root, spec = source(tmp_path)
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    result = preparation.prepare([spec], tmp_path / "out")
    assert result["status"] == "complete"
    record = result["records"][0]
    assert record["case_id"] == "case" and record["capture_id"] is None
    assert record["operation"] == "copy_compatible"
    assert record["script"]["speech_verified"] is False
    assert record["source_audio"]["sha256"] == record["prepared_audio"]["sha256"]
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before
    assert (tmp_path / "out" / "manifest.csv").is_file()
    with pytest.raises(FileExistsError):
        preparation.prepare([spec], tmp_path / "out")


def test_missing_compatible_is_failure_without_explicit_recovery(tmp_path):
    root, spec = source(tmp_path)
    (root / "case.wav").unlink()
    with pytest.raises(FileNotFoundError):
        preparation.prepare([spec], tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_explicit_recovery_command_and_source_hash_are_recorded(tmp_path):
    root, spec = source(tmp_path)
    wav = (root / "case.wav").read_bytes()
    (root / "case.wav").unlink()
    executable = tmp_path / "fake-ffmpeg"
    executable.write_text(
        "#!/usr/bin/env python3\nimport pathlib,sys\npathlib.Path(sys.argv[-1]).write_bytes("
        + repr(wav)
        + ")\n"
    )
    executable.chmod(0o755)
    result = preparation.prepare(
        [spec], tmp_path / "out", recover_missing=True, ffmpeg=str(executable)
    )
    record = result["records"][0]
    assert record["operation"] == "explicit_missing_derivative_recovery"
    assert record["source_audio"]["path"] == str(root / "case.aac")
    assert record["command"][1:3] == ["-nostdin", "-n"]
    assert record["missing_compatible_source"] == str(root / "case.wav")
    assert (root / "case.aac").read_bytes() == b"original acoustic bytes"
    assert not (root / "case.wav").exists()


def test_duplicate_cases_fail_before_output_and_malformed_wav_is_not_accepted(tmp_path):
    root, spec = source(tmp_path)
    with pytest.raises(ValueError, match="Duplicate"):
        preparation.prepare([spec, spec], tmp_path / "duplicate")
    assert not (tmp_path / "duplicate").exists()
    (root / "case.wav").write_bytes(b"not wave")
    with pytest.raises((ValueError, EOFError, wave.Error)):
        preparation.prepare([spec], tmp_path / "invalid")
    report = json.loads((tmp_path / "invalid" / "preparation.json").read_text())
    assert report["status"] == "failed"


def test_cli_reports_failure_and_refuses_output_reuse(tmp_path, capsys):
    root, spec = source(tmp_path)
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps([spec]))
    arguments = ["--spec", str(spec_path), "--output-dir", str(tmp_path / "out")]
    assert preparation.main(arguments) == 0
    assert json.loads(capsys.readouterr().out)["records"] == 1
    with pytest.raises(SystemExit) as error:
        preparation.main(arguments)
    assert error.value.code == 1
    assert "Preparation failed" in capsys.readouterr().err
    (root / "case.wav").unlink()
    with pytest.raises(SystemExit) as error:
        preparation.main(["--spec", str(spec_path), "--output-dir", str(tmp_path / "missing")])
    assert error.value.code == 1
    assert not (tmp_path / "missing").exists()

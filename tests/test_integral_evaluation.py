"""Evaluator contract tests without database or model initialization."""

import json
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from homex_nlp.asr import AsrService

from scripts.evaluation import run_eval_a_b as evaluation


@pytest.fixture(autouse=True)
def catalogo_estructural():
    pass


@pytest.fixture(autouse=True)
def transiciones_pedido():
    pass


class Transcriber:
    model_version = "synthetic-test-only"

    def transcribe(self, path):
        assert path.exists()
        self.effective_path = path
        yield 0.0, 0.5, " Un escritorio "
        yield 0.5, 1.0, " de melamina. "


class Adapter:
    def __init__(self):
        self.calls = []

    def extraer(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            resultado_original={
                "candidates": [{"candidate_id": "c15", "case_id": "collision", "label": "TYPE"}]
            },
            latencia_nlp_ms=2,
        )


def project(raw):
    return {"pendientes": [{"id": "shared", "capture_id": "collision", "codigo": "REVIEW"}]}


def wav_file(tmp_path):
    path = tmp_path / "record.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 16000)
    return path


def test_effective_service_preserves_audio_and_metadata(tmp_path):
    audio = wav_file(tmp_path)
    original = audio.read_bytes()
    adapter = Adapter()
    transcriber = Transcriber()
    record = evaluation.evaluate_audio("case", audio, AsrService(transcriber), adapter, project)
    assert record["errors"] == []
    assert audio.read_bytes() == original
    assert transcriber.effective_path != audio
    assert not transcriber.effective_path.exists()
    assert record["asr"]["text_original"] == "Un escritorio de melamina."
    assert record["asr"]["model_version"] == "synthetic-test-only"
    assert len(record["asr"]["segments"]) == 2
    assert "language_probability" not in record["asr"]
    assert adapter.calls[0]["texto"] == record["asr"]["text_original"]


@pytest.mark.parametrize(
    "kind", ["invalid_suffix", "too_large", "empty", "missing", "symlink", "inference"]
)
def test_service_failure_is_explicit_without_nlp_fallback(tmp_path, kind):
    audio = wav_file(tmp_path)
    service = AsrService(Transcriber(), max_bytes=1 if kind == "too_large" else 25000000)
    if kind == "invalid_suffix":
        audio = audio.rename(audio.with_suffix(".invalid"))
    elif kind == "empty":
        audio.write_bytes(b"")
    elif kind == "missing":
        audio = tmp_path / "missing.wav"
    elif kind == "symlink":
        link = tmp_path / "link.wav"
        link.symlink_to(audio)
        audio = link
    elif kind == "inference":

        class Broken(Transcriber):
            def transcribe(self, path):
                raise RuntimeError("model failed")

        service = AsrService(Broken())
    adapter = Adapter()
    record = evaluation.evaluate_audio("case", audio, service, adapter, project)
    assert record["errors"][0]["stage"] == "asr"
    assert record["asr"] is None
    assert record["resultado_nlp"] is None
    assert adapter.calls == []


def test_evaluation_identity_never_fabricates_source_capture():
    adapter = Adapter()
    record = evaluation.evaluate_text("case", "text", adapter, project, mode="B_GUION_ORIGINAL")
    other = evaluation.evaluate_text("case", "text", adapter, project, mode="A_AUDIO_REAL")
    repeat = evaluation.evaluate_text("case", "text", adapter, project, mode="B_GUION_ORIGINAL")
    assert record["capture_id"] is None
    assert other["capture_id"] is None
    assert len({row["evaluation_id"] for row in (record, other, repeat)}) == 3
    assert adapter.calls[0]["solicitud_id"] == record["evaluation_id"]


def test_explicit_source_capture_is_preserved():
    record = evaluation.evaluate_text(
        "case", "text", Adapter(), project, mode="B_GUION_ORIGINAL", capture_id="source-42"
    )
    assert record["capture_id"] == "source-42"
    assert record["request"]["solicitud_id"] == record["evaluation_id"] != "source-42"


def test_export_ids_cannot_overwrite_parent_identity():
    record = evaluation.evaluate_text("case", "text", Adapter(), project, mode="B_GUION_ORIGINAL")
    candidates, pending = evaluation.export_entities(record)
    assert candidates[0]["case_id"] == "case"
    assert candidates[0]["candidate_id"] == "c15"
    assert pending[0]["pending_id"] == "shared"
    assert candidates[0]["capture_id"] is pending[0]["capture_id"] is None
    assert candidates[0]["evaluation_id"] == pending[0]["evaluation_id"] == record["evaluation_id"]
    assert candidates[0]["source_entity"] == record["resultado_nlp"]["candidates"][0]
    assert candidates[0]["source_entity"]["case_id"] == "collision"
    assert pending[0]["source_entity"]["capture_id"] == "collision"
    assert "id" not in candidates[0]


@pytest.mark.parametrize("stage", ["nlp", "projection"])
def test_stage_errors_are_recorded(stage):
    def broken(*args, **kwargs):
        raise ValueError("failed")

    adapter = Adapter()
    if stage == "nlp":
        adapter.extraer = broken
    record = evaluation.evaluate_text(
        "case",
        "text",
        adapter,
        broken if stage == "projection" else project,
        mode="B_GUION_ORIGINAL",
    )
    assert record["errors"][0]["stage"] == stage


def test_output_refuses_existing_directory_before_loading_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(evaluation, "load_runtime", lambda: pytest.fail("runtime initialized"))
    with pytest.raises(FileExistsError):
        evaluation.main(
            [
                "--output-dir",
                str(tmp_path),
                "--manifest",
                "missing",
                "--audio-dir",
                "missing",
                "--ingestion-dir",
                "missing",
                "--evaluation-kind",
                "corrected",
            ]
        )


def test_cli_help_and_no_import_side_effects():
    result = subprocess.run(
        [sys.executable, str(Path(evaluation.__file__)), "--help"], capture_output=True, text=True
    )
    assert result.returncode == 0
    assert "--evaluation-kind" in result.stdout
    assert "--manifest" in result.stdout
    assert len(evaluation.CONTROLS) == 9
    assert evaluation.CONTROLS[4][0] == "CTRL-05_DESCUENTO"


def test_git_metadata_has_full_sha_and_status():
    metadata = evaluation.git_state(Path(__file__).parents[1])
    assert len(metadata["commit"]) == 40
    assert isinstance(metadata["status_porcelain"], str)


@pytest.mark.parametrize("capture_id", [None, "source-42"])
def test_failed_run_returns_nonzero_and_writes_separate_streams(tmp_path, monkeypatch, capture_id):
    source = tmp_path / "input"
    source.mkdir()
    manifest = source / "manifest.csv"
    manifest.write_text(
        "id,ruta_guion,titulo,categoria,capture_id\n"
        f"case,reference.txt,Title,Desk,{capture_id or ''}\n"
    )
    (source / "reference.txt").write_text("Un escritorio")
    monkeypatch.setattr(
        evaluation,
        "load_runtime",
        lambda: (AsrService(Transcriber()), Adapter(), project, {"test": True}),
    )
    output = tmp_path / "corrected"
    code = evaluation.main(
        [
            "--output-dir",
            str(output),
            "--manifest",
            str(manifest),
            "--audio-dir",
            str(source),
            "--ingestion-dir",
            str(source),
            "--evaluation-kind",
            "corrected",
        ]
    )
    assert code == 1
    audio = json.loads((output / "01_AUDIO_REAL/resultados_completos.jsonl").read_text())
    text = json.loads((output / "02_GUIONES_ORIGINALES/resultados_completos.jsonl").read_text())
    assert audio["errors"][0]["stage"] == "asr"
    assert text["errors"] == []
    assert audio["capture_id"] == text["capture_id"] == capture_id
    assert audio["evaluation_id"] != text["evaluation_id"]
    metadata = json.loads((output / "00_RESUMEN/ENTORNO_Y_VERSIONES.json").read_text())
    assert metadata["evaluation_kind"] == "corrected"

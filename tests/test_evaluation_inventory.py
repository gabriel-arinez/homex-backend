"""Read-only evidence inventory and explicit historical schema adaptation."""

import json

import pytest

from scripts.evaluation import inventory_inputs as inventory
from scripts.evaluation import run_eval_a_b as evaluation


@pytest.fixture(autouse=True)
def catalogo_estructural():
    pass


@pytest.fixture(autouse=True)
def transiciones_pedido():
    pass


def test_historical_bom_semicolon_requires_explicit_script_reference(tmp_path):
    manifest = tmp_path / "manifiesto.csv"
    manifest.write_text(
        "\ufeffid;categoria;ruta_audio_esperada;ruta_audio_compatible_asr\n"
        "MP-0001;muebles_pedido;01_muebles_pedido/audios/MP-0001.aac;"
        "01_muebles_pedido/audios_asr/MP-0001.wav\n",
        encoding="utf-8",
    )
    rows = inventory.read_manifest(manifest)
    assert rows[0]["id"] == "MP-0001"
    with pytest.raises(ValueError, match="references"):
        inventory.read_script(rows[0], tmp_path, {})
    references = tmp_path / "reference.jsonl"
    references.write_text(json.dumps({"id": "MP-0001", "guion": "Dos mesas"}) + "\n")
    text, metadata = inventory.read_script(rows[0], tmp_path, inventory.read_references(references))
    assert text == "Dos mesas"
    assert metadata["reference_kind"] == "source_script"
    assert metadata["speech_verified"] is False
    assert metadata["path"] == str(references)
    selected = inventory.select_audio(rows[0], tmp_path, ".aac", "ruta_audio_esperada")
    assert selected == tmp_path / "01_muebles_pedido/audios/MP-0001.aac"


def test_comma_manifest_keeps_explicit_script_and_flat_audio_behavior(tmp_path):
    path = tmp_path / "manifest.csv"
    path.write_text("id,ruta_guion,ruta_aac\ncase,script.txt,nested/case.aac\n")
    (tmp_path / "script.txt").write_text("Original reference")
    row = inventory.read_manifest(path)[0]
    assert inventory.select_audio(row, tmp_path, ".aac", None) == tmp_path / "case.aac"
    assert inventory.select_audio(row, tmp_path, ".aac", "ruta_aac") == tmp_path / "nested/case.aac"
    text, metadata = inventory.read_script(row, tmp_path, {})
    assert text == "Original reference"
    assert metadata["speech_verified"] is False
    with pytest.raises(ValueError, match="audio path"):
        inventory.select_audio(row, tmp_path, ".aac", "missing_column")


def test_inventory_keeps_duplicate_copies_and_missing_wav_visible(tmp_path):
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "first").mkdir()
    (root / "second").mkdir()
    for folder in ("first", "second"):
        (root / folder / "case.aac").write_bytes(b"same original bytes")
    (root / "script.txt").write_text("Read this")
    (root / ".env").write_text("DO_NOT_READ=true")
    manifest = root / "manifest.csv"
    manifest.write_text(
        "id,ruta_aac,ruta_wav,ruta_guion\ncase,first/case.aac,first/case.wav,script.txt\n"
    )
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = inventory.build_inventory([("historical", root)], manifests=[manifest])
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert len(result["duplicate_hashes"]) == 1
    copies = result["duplicate_hashes"][0]["copies"]
    assert {p["relative_path"] for p in copies} == {"first/case.aac", "second/case.aac"}
    assert all(p["group"] == "historical" for p in copies)
    assert len(result["manifests"][0]["cases"]) == 1
    case = result["manifests"][0]["cases"][0]
    assert case["case_id"] == "case"
    assert case["declared_paths"]["ruta_aac"]["available"] is True
    assert case["declared_paths"]["ruta_wav"]["available"] is False
    assert len(case["audio_filename_matches"]) == 2
    assert not any(p["relative_path"] == ".env" for p in result["files"])


def test_inventory_cli_is_exclusive_and_hashes_explicit_inputs(tmp_path):
    root = tmp_path / "inputs"
    root.mkdir()
    model = root / "model.bin"
    model.write_bytes(b"model")
    wheel = root / "package.whl"
    wheel.write_bytes(b"wheel")
    catalog = root / "catalog.json"
    catalog.write_text("{}")
    config = root / "safe-config.json"
    config.write_text("{}")
    output = tmp_path / "inventory.json"
    args = [
        "--output",
        str(output),
        "--model",
        str(model),
        "--wheel",
        str(wheel),
        "--catalog",
        str(catalog),
        "--config",
        str(config),
    ]
    assert inventory.main(args) == 0
    first = output.read_bytes()
    result = json.loads(first)
    assert len(result["files"]) == 4
    assert {f["group"] for f in result["files"]} == {"model", "wheel", "catalog", "config"}
    assert all(len(f["sha256"]) == 64 for f in result["files"])
    with pytest.raises(FileExistsError):
        inventory.main(args)
    assert output.read_bytes() == first
    with pytest.raises(ValueError, match="sensitive"):
        inventory.build_inventory([], explicit=[("config", root / ".env")])


def test_historical_runner_preserves_separate_reference_stage(tmp_path, monkeypatch):
    manifest = tmp_path / "historical.csv"
    manifest.write_text("\ufeffid;ruta_audio_esperada\nMP-0001;nested/MP-0001.aac\n")
    references = tmp_path / "reference.jsonl"
    references.write_text('{"id":"MP-0001","guion":"Dos mesas"}\n')

    class Adapter:
        def extraer(self, **kwargs):
            from types import SimpleNamespace

            return SimpleNamespace(resultado_original={"candidates": []}, latencia_nlp_ms=0)

    class Service:
        def transcribe(self, path):
            pytest.fail("Missing source must not invoke ASR")

    monkeypatch.setattr(
        evaluation, "load_runtime", lambda: (Service(), Adapter(), lambda r: {}, {})
    )
    output = tmp_path / "evaluation"
    code = evaluation.main(
        [
            "--manifest",
            str(manifest),
            "--audio-dir",
            str(tmp_path),
            "--ingestion-dir",
            str(tmp_path),
            "--references",
            str(references),
            "--audio-path-field",
            "ruta_audio_esperada",
            "--output-dir",
            str(output),
            "--evaluation-kind",
            "corrected",
        ]
    )
    assert code == 1
    audio = json.loads((output / "01_AUDIO_REAL/resultados_completos.jsonl").read_text())
    text = json.loads((output / "02_GUIONES_ORIGINALES/resultados_completos.jsonl").read_text())
    assert audio["errors"][0]["stage"] == "asr"
    assert text["texto_enviado_nlp"] == "Dos mesas"
    assert text["reference"]["speech_verified"] is False
    assert text["evaluation_id"] != audio["evaluation_id"]


def test_inventory_missing_selection_and_symlink_are_not_success(tmp_path):
    missing = tmp_path / "missing.bin"
    output = tmp_path / "missing-inventory.json"
    assert inventory.main(["--model", str(missing), "--output", str(output)]) == 1
    assert json.loads(output.read_text())["skipped"][0]["reason"] == "missing_or_symlink"
    model = tmp_path / "model.bin"
    model.write_bytes(b"original model")
    link = tmp_path / "link.bin"
    link.symlink_to(model)
    result = inventory.build_inventory([], explicit=[("model", link)])
    assert result["files"] == []
    assert result["skipped"][0]["reason"] == "missing_or_symlink"
    assert model.read_bytes() == b"original model"


def test_manifest_datasets_are_not_merged_by_repeated_case_id(tmp_path):
    roots = []
    manifests = []
    for dataset in ("historical", "lote02"):
        root = tmp_path / dataset
        root.mkdir()
        (root / "same.aac").write_bytes(b"same bytes")
        manifest = root / "manifest.csv"
        manifest.write_text("id,ruta_aac\nsame,same.aac\n")
        roots.append((dataset, root))
        manifests.append(manifest)
    result = inventory.build_inventory(roots, manifests=manifests)
    assert len(result["manifests"]) == 2
    assert all(len(report["cases"]) == 1 for report in result["manifests"])
    audio_copies = [
        group for group in result["duplicate_hashes"] if group["copies"][0]["kind"] == "audio"
    ]
    assert {copy["group"] for copy in audio_copies[0]["copies"]} == {"historical", "lote02"}

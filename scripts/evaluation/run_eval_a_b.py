#!/usr/bin/env python3
"""Run explicitly separated effective-ASR and reference-text evaluations."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter
from uuid import uuid4

if __package__:
    from .inventory_inputs import read_manifest, read_references, read_script, select_audio
else:
    from inventory_inputs import read_manifest, read_references, read_script, select_audio

MONEDA = "BOB"
CONTROLS = [
    (
        "CTRL-01_CANT_1_SIN_MOD",
        "Un escritorio de melamina de 120 cm de ancho, precio 1500 bolivianos.",
    ),
    (
        "CTRL-02_CANT_3_SIN_MOD",
        "Tres escritorios de melamina de 120 cm de ancho, precio 1500 bolivianos.",
    ),
    (
        "CTRL-03_CANT_3_UNITARIO",
        "Tres escritorios de melamina de 120 cm de ancho, precio unitario 1500 bolivianos.",
    ),
    (
        "CTRL-04_CANT_3_TOTAL",
        "Tres escritorios de melamina de 120 cm de ancho, precio total 4500 bolivianos.",
    ),
    (
        "CTRL-05_DESCUENTO",
        "Un estante de melamina de 180 cm de alto, precio 2000 bolivianos "
        "con descuento del 10 por ciento.",
    ),
    ("CTRL-06_MONEDA_USD_EN_BOB", "Una credenza de 150 cm de ancho, precio 300 dólares."),
    (
        "CTRL-07_DIM_INFERIDA_VS_EXP",
        "Una mesa de 1.20 de ancho, 75 centímetros de alto y 60 de profundidad.",
    ),
    (
        "CTRL-08_GARANTIA_ENTREGA",
        "Un ropero de melamina de 18 mm, entrega en 10 días, instalación incluida, "
        "garantía de un año, precio 3200 bolivianos.",
    ),
    (
        "CTRL-09_MUEBLE_FUERA_CATALOGO",
        "Una pérgola de madera tajibo de 3 metros por 4 metros, precio 8500 bolivianos.",
    ),
]


def git_state(repo: Path) -> dict:
    """Record the exact revision and dirty state, not an ambiguous describe tag."""

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    return {
        "path": str(repo.resolve()),
        "commit": git("rev-parse", "HEAD"),
        "status_porcelain": git("status", "--porcelain=v1", "--untracked-files=all"),
    }


def error(stage: str, exc: Exception) -> dict:
    result = {"stage": stage, "type": type(exc).__name__, "message": str(exc)}
    detail = getattr(exc, "detail", None)
    if detail is not None and hasattr(detail, "model_dump"):
        result["detail"] = detail.model_dump(mode="json")
    return result


def base_record(case_id: str, mode: str, *, capture_id: str | None = None) -> dict:
    return {
        "case_id": case_id,
        "capture_id": capture_id,
        "evaluation_id": str(uuid4()),
        "modo": mode,
        "asr": None,
        "resultado_nlp": None,
        "proyeccion_backend": None,
        "errors": [],
    }


def run_nlp(record: dict, text: str, adapter, projector) -> dict:
    record["texto_enviado_nlp"] = text
    record["request"] = {"solicitud_id": record["evaluation_id"], "texto": text, "moneda": MONEDA}
    started = perf_counter()
    try:
        result = adapter.extraer(**record["request"])
        record["resultado_nlp"] = result.resultado_original
        record["latencia_nlp_ms"] = result.latencia_nlp_ms
    except Exception as exc:
        record["errors"].append(error("nlp", exc))
        return record
    finally:
        record["elapsed_nlp_ms"] = int((perf_counter() - started) * 1000)
    started = perf_counter()
    try:
        record["proyeccion_backend"] = projector(record["resultado_nlp"])
    except Exception as exc:
        record["errors"].append(error("projection", exc))
    finally:
        record["latencia_proyeccion_ms"] = int((perf_counter() - started) * 1000)
    return record


def evaluate_text(
    case_id: str, text: str, adapter, projector, *, mode: str, capture_id: str | None = None
) -> dict:
    return run_nlp(base_record(case_id, mode, capture_id=capture_id), text, adapter, projector)


def evaluate_audio(
    case_id: str, audio: Path, service, adapter, projector, *, capture_id: str | None = None
) -> dict:
    record = base_record(case_id, "A_AUDIO_REAL", capture_id=capture_id)
    record["audio_path"] = str(audio)
    try:
        # AsrService deletes its input even on failure. Never give it corpus originals.
        if audio.is_symlink() or not audio.is_file():
            raise ValueError("Audio source must be an existing regular, non-symlink file")
        with tempfile.TemporaryDirectory(prefix="homex-evaluation-") as directory:
            copied = Path(directory) / ("audio" + audio.suffix)
            shutil.copyfile(audio, copied)
            result = service.transcribe(copied)
        record["asr"] = result.model_dump(mode="json")
    except Exception as exc:
        record["errors"].append(error("asr", exc))
        return record
    # Match the backend pipeline: do not substitute script text or raw model output.
    return run_nlp(record, result.text_original, adapter, projector)


def export_entities(record: dict) -> tuple[list, list]:
    identity = {key: record[key] for key in ("case_id", "capture_id", "evaluation_id", "modo")}

    def export(items, id_key):
        rows = []
        for item in items:
            payload = {key: value for key, value in item.items() if key != "id"}
            # Payload cannot overwrite either the capture or the corpus identity.
            rows.append(
                {
                    **payload,
                    **identity,
                    id_key: item.get(id_key, item.get("id")),
                    "source_entity": dict(item),
                }
            )
        return rows

    candidates = (record.get("resultado_nlp") or {}).get("candidates", [])
    pending = (record.get("proyeccion_backend") or {}).get("pendientes", [])
    return export(candidates, "candidate_id"), export(pending, "pending_id")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_runtime():
    """Importing helpers or using --help must not initialize Django or an ASR model."""
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")
    django.setup()
    import homex_nlp
    from django.conf import settings

    from apps.capturas.asr import construir_servicio_asr
    from apps.capturas.nlp.adapter import AdaptadorNLP
    from apps.capturas.proyeccion_prf03 import proyectar

    metadata = {
        "homex_nlp_version": homex_nlp.__version__,
        "asr": {
            "model_path": str(settings.HOMEX_ASR_MODEL_PATH),
            "device": settings.HOMEX_ASR_DEVICE,
            "compute_type": settings.HOMEX_ASR_COMPUTE_TYPE,
        },
    }
    return construir_servicio_asr(), AdaptadorNLP(), proyectar, metadata


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Comma/semicolon CSV with id; ruta_guion or explicit --references",
    )
    parser.add_argument(
        "--audio-dir", type=Path, required=True, help="Read-only corpus audio directory"
    )
    parser.add_argument("--ingestion-dir", type=Path, required=True, help="Reference-script root")
    parser.add_argument(
        "--references",
        type=Path,
        help="Explicit source-script JSONL with id/guion for historical manifests",
    )
    parser.add_argument(
        "--audio-path-field", help="Manifest audio path column relative to --audio-dir; no fallback"
    )
    parser.add_argument(
        "--audio-extension", default=".aac", help="Original audio suffix (default .aac)"
    )
    parser.add_argument(
        "--output-dir", type=Path, required=True, help="New directory; never overwritten"
    )
    parser.add_argument(
        "--evaluation-kind",
        choices=["corrected", "new"],
        required=True,
        help="Keep archived original evaluations outside this output",
    )
    parser.add_argument(
        "--repo",
        action="append",
        type=Path,
        default=[],
        help="Additional repository revision/status to record; repeatable",
    )
    args = parser.parse_args(argv)
    # Exclusive directory creation is intentional, even for an existing empty directory.
    args.output_dir.mkdir(parents=True, exist_ok=False)
    backend = Path(__file__).resolve().parents[2]
    metadata = {
        "evaluation_kind": args.evaluation_kind,
        "python_version": sys.version,
        "platform": platform.platform(),
        "moneda_contexto": MONEDA,
        "git_revs": [git_state(repo) for repo in [backend, *args.repo]],
    }
    manifest = read_manifest(args.manifest)
    references = read_references(args.references)
    service, adapter, projector, runtime_metadata = load_runtime()
    metadata.update(runtime_metadata)
    summary = args.output_dir / "00_RESUMEN"
    summary.mkdir()
    (summary / "ENTORNO_Y_VERSIONES.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    shutil.copyfile(args.manifest, summary / "INVENTARIO_CORPUS.csv")
    audio_rows, text_rows, candidate_rows, pending_rows = [], [], [], []
    for row in manifest:
        case_id = row["id"]
        capture_id = row.get("capture_id") or None
        try:
            audio_path = select_audio(
                row, args.audio_dir, args.audio_extension, args.audio_path_field
            )
            audio = evaluate_audio(
                case_id, audio_path, service, adapter, projector, capture_id=capture_id
            )
        except Exception as exc:
            audio = base_record(case_id, "A_AUDIO_REAL", capture_id=capture_id)
            audio["errors"].append(error("asr", exc))
        try:
            reference, reference_metadata = read_script(row, args.ingestion_dir, references)
            text = evaluate_text(
                case_id,
                reference,
                adapter,
                projector,
                mode="B_GUION_ORIGINAL",
                capture_id=capture_id,
            )
            text["guion_original"] = reference
            text["reference"] = reference_metadata
        except Exception as exc:
            text = base_record(case_id, "B_GUION_ORIGINAL", capture_id=capture_id)
            text["errors"].append(error("reference", exc))
        audio_rows.append(audio)
        text_rows.append(text)
        for record in (audio, text):
            candidates, pending = export_entities(record)
            candidate_rows.extend(candidates)
            pending_rows.extend(pending)
    controls = [
        evaluate_text(cid, text, adapter, projector, mode="CONTROL") for cid, text in CONTROLS
    ]
    streams = {
        "01_AUDIO_REAL/resultados_completos.jsonl": audio_rows,
        "01_AUDIO_REAL/transcripciones_asr.jsonl": [
            {key: row[key] for key in ("case_id", "capture_id", "evaluation_id", "asr", "errors")}
            for row in audio_rows
        ],
        "02_GUIONES_ORIGINALES/resultados_completos.jsonl": text_rows,
        "04_CLASIFICACION/candidatos_completos.jsonl": candidate_rows,
        "05_PROYECCION_BACKEND/pendientes_completos.jsonl": pending_rows,
        "08_CONTROLES_DIAGNOSTICOS/resultados.jsonl": controls,
    }
    for relative, rows in streams.items():
        write_jsonl(args.output_dir / relative, rows)
    return int(any(row["errors"] for row in [*audio_rows, *text_rows, *controls]))


if __name__ == "__main__":
    raise SystemExit(main())

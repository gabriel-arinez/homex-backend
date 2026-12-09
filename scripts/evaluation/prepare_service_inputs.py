#!/usr/bin/env python3
"""Prepare explicitly declared ASR derivatives without modifying source corpora."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import wave
from pathlib import Path

from scripts.evaluation.inventory_inputs import (
    hash_file,
    read_manifest,
    read_references,
    read_script,
    select_audio,
)


def identity(path):
    return {"path": str(path), "sha256": hash_file(path), "bytes": path.stat().st_size}


def validate_wave(path):
    with wave.open(str(path), "rb") as stream:
        if (
            stream.getnchannels(),
            stream.getsampwidth(),
            stream.getframerate(),
            stream.getcomptype(),
        ) != (1, 2, 16000, "NONE") or stream.getnframes() == 0:
            raise ValueError(f"Expected nonempty mono PCM16 16000Hz WAV: {path}")


def prepare(specifications, output, *, recover_missing=False, ffmpeg="ffmpeg"):
    """Preflight all declared sources; retain an explicit failure report after materialization."""
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    planned, seen = [], set()
    if not specifications:
        raise ValueError("At least one explicitly mapped corpus is required")
    for spec in specifications:
        manifest = Path(spec["manifest"]).resolve()
        references_path = Path(spec["references"]).resolve() if spec.get("references") else None
        references = read_references(references_path)
        for row in read_manifest(manifest):
            if row["id"] in seen:
                raise ValueError(f"Duplicate case ID across declared corpora: {row['id']}")
            seen.add(row["id"])
            text, script = read_script(row, Path(spec["script_root"]).resolve(), references)
            compatible = select_audio(
                row, Path(spec["audio_root"]).resolve(), ".wav", spec.get("audio_field")
            )
            original = select_audio(
                row, Path(spec["original_root"]).resolve(), ".aac", spec.get("original_field")
            )
            if not original.is_file():
                raise FileNotFoundError(original)
            missing = not compatible.is_file()
            if missing and not recover_missing:
                raise FileNotFoundError(compatible)
            source = original if missing else compatible
            planned.append(
                (row, text, script, compatible, original, source, missing, identity(manifest))
            )
    output.mkdir(parents=False, exist_ok=False)
    report = {
        "status": "preparing",
        "speech_verified": False,
        "recover_missing_explicitly_selected": recover_missing,
        "records": [],
    }
    try:
        (output / "audio").mkdir()
        (output / "scripts").mkdir()
        rows = []
        for index, (
            row,
            text,
            script,
            compatible,
            original,
            source,
            missing,
            manifest,
        ) in enumerate(planned, 1):
            destination = output / "audio" / f"{index:04d}.wav"
            script_file = output / "scripts" / f"{index:04d}.txt"
            source_before, original_before = identity(source), identity(original)
            record = {
                "case_id": row["id"],
                "capture_id": row.get("capture_id") or None,
                "manifest": manifest,
                "source_audio": source_before,
                "original_audio": original_before,
                "script": {
                    **script,
                    "source_file_sha256": hash_file(Path(script["path"])),
                    "normalized_text_sha256": hashlib.sha256(text.encode()).hexdigest(),
                },
                "operation": "explicit_missing_derivative_recovery"
                if missing
                else "copy_compatible",
                "missing_compatible_source": str(compatible) if missing else None,
            }
            report["records"].append(record)
            if missing:
                command = [
                    ffmpeg,
                    "-nostdin",
                    "-n",
                    "-i",
                    str(source),
                    "-map",
                    "0:a:0",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(destination),
                ]
                record["command"] = command
                record["converter"] = identity(Path(shutil.which(ffmpeg) or ffmpeg).resolve())
                completed = subprocess.run(command, capture_output=True, text=True, check=False)
                record["conversion"] = {
                    "exit_code": completed.returncode,
                    "stdout": completed.stdout,
                    "stderr": completed.stderr,
                }
                if completed.returncode:
                    raise ValueError(f"Explicit derivative conversion failed for {row['id']}")
            else:
                shutil.copyfile(source, destination)
            validate_wave(destination)
            if identity(source) != source_before or identity(original) != original_before:
                raise ValueError(f"Source changed during preparation: {row['id']}")
            record["prepared_audio"] = identity(destination)
            script_file.write_text(text + "\n", encoding="utf-8")
            rows.append(
                {
                    "id": row["id"],
                    "capture_id": row.get("capture_id") or "",
                    "categoria": row.get("categoria", ""),
                    "ruta_wav": str(destination.relative_to(output)),
                    "ruta_guion": str(script_file.relative_to(output)),
                }
            )
        with (output / "manifest.csv").open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=["id", "capture_id", "categoria", "ruta_wav", "ruta_guion"]
            )
            writer.writeheader()
            writer.writerows(rows)
        report["status"] = "complete"
    except Exception as exc:
        report.update(status="failed", error={"type": type(exc).__name__, "message": str(exc)})
        raise
    finally:
        (output / "preparation.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--spec", type=Path, required=True, help="JSON list of explicit corpus path mappings"
    )
    parser.add_argument(
        "--output-dir", type=Path, required=True, help="New directory; existing paths are refused"
    )
    parser.add_argument(
        "--recover-missing",
        action="store_true",
        help=(
            "Explicitly derive missing compatible WAVs from declared originals; "
            "never an ASR fallback"
        ),
    )
    parser.add_argument(
        "--ffmpeg",
        default="ffmpeg",
        help="Local converter executable, used only with explicit missing-derivative recovery",
    )
    args = parser.parse_args(argv)
    try:
        report = prepare(
            json.loads(args.spec.read_text(encoding="utf-8")),
            args.output_dir,
            recover_missing=args.recover_missing,
            ffmpeg=args.ffmpeg,
        )
    except (OSError, ValueError, KeyError, TypeError, wave.Error, EOFError) as exc:
        parser.exit(1, f"Preparation failed: {exc}\n")
    print(json.dumps({"status": report["status"], "records": len(report["records"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

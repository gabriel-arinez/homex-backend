#!/usr/bin/env python3
"""Hash explicitly selected local evidence without inference or input mutation."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import stat
import tempfile
from collections import defaultdict
from pathlib import Path

AUDIO = {".aac", ".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm", ".mp4"}
SELECTED = AUDIO | {
    ".txt",
    ".md",
    ".json",
    ".jsonl",
    ".csv",
    ".py",
    ".ts",
    ".js",
    ".sh",
    ".yaml",
    ".yml",
    ".toml",
    ".bin",
    ".whl",
    ".ps1",
    ".cmd",
}
PATH_FIELDS = (
    "ruta_audio_esperada",
    "ruta_audio_compatible_asr",
    "ruta_aac",
    "ruta_wav",
    "ruta_guion",
)


def sensitive(path: Path) -> bool:
    return any(
        part.startswith(".env")
        or part.lower()
        in {
            ".ssh",
            ".aws",
            ".gnupg",
            "credentials",
            "secrets",
            "node_modules",
            ".git",
            ".venv",
            "venv",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
        }
        for part in path.parts
    ) or path.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}


def regular(path: Path) -> bool:
    return path.exists() and not path.is_symlink() and stat.S_ISREG(path.stat().st_mode)


def within(root: Path, raw: str) -> Path:
    path = root / raw
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Input path escapes declared root: {raw}")
    return path


def read_manifest(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        first = stream.readline()
        stream.seek(0)
        rows = list(csv.DictReader(stream, delimiter=";" if ";" in first else ","))
    if not rows or any(not row.get("id") for row in rows):
        raise ValueError(f"Manifest requires nonempty id rows: {path}")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError(f"Manifest contains duplicate case IDs: {path}")
    return rows


def read_references(path: Path | None) -> dict:
    references = {}
    if path is None:
        return references
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            case_id = row["id"]
            if case_id in references:
                raise ValueError(f"Duplicate reference case ID: {case_id}")
            if not isinstance(row.get("guion"), str):
                raise ValueError(
                    "Reference JSONL requires id and guion, never audio text substitution"
                )
            references[case_id] = (row["guion"], path)
    return references


def read_script(row: dict, ingestion_root: Path, references: dict) -> tuple[str, dict]:
    if row.get("ruta_guion"):
        path = within(ingestion_root, row["ruta_guion"])
        text = path.read_text(encoding="utf-8-sig")
    elif row["id"] in references:
        text, path = references[row["id"]]
    else:
        raise ValueError("Historical manifest requires explicit --references JSONL with id/guion")
    return text.strip(), {
        "path": str(path),
        "reference_kind": "source_script",
        "speech_verified": False,
    }


def select_audio(row: dict, audio_root: Path, extension: str, field: str | None) -> Path:
    if field is not None:
        if not row.get(field):
            raise ValueError(f"Missing explicit audio path field: {field}")
        return within(audio_root, row[field])
    return within(audio_root, row["id"] + extension)


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_inventory(roots: list[tuple[str, Path]], *, manifests=(), explicit=()) -> dict:
    files, skipped, errors = [], [], []

    def add(group, root, path):
        if sensitive(path):
            skipped.append({"group": group, "path": str(path), "reason": "sensitive_or_excluded"})
            return
        if not regular(path):
            skipped.append({"group": group, "path": str(path), "reason": "not_regular_or_symlink"})
            return
        try:
            before = path.stat()
            digest = hash_file(path)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("Input changed while hashing")
            files.append(
                {
                    "group": group,
                    "root": str(root),
                    "path": str(path),
                    "relative_path": str(path.relative_to(root)),
                    "bytes": after.st_size,
                    "sha256": digest,
                    "kind": "audio" if path.suffix.lower() in AUDIO else "artifact",
                }
            )
        except (OSError, ValueError) as exc:
            errors.append({"path": str(path), "error": str(exc)})

    selections = [*explicit, *(("manifest", path) for path in manifests)]
    for group, raw in [*roots, *selections]:
        path = raw.absolute()
        if sensitive(path):
            raise ValueError(f"Refusing sensitive input: {path}")
        if path.is_symlink() or not path.exists():
            skipped.append({"group": group, "path": str(path), "reason": "missing_or_symlink"})
            continue
        if path.is_file():
            add(group, path.parent, path)
            continue
        for directory, directories, names in os.walk(path, followlinks=False):
            directories[:] = sorted(
                d
                for d in directories
                if not sensitive(Path(directory) / d) and not (Path(directory) / d).is_symlink()
            )
            for name in sorted(names):
                child = Path(directory) / name
                if child.suffix.lower() in SELECTED:
                    add(group, path, child)
    duplicates = defaultdict(list)
    for item in files:
        duplicates[item["sha256"]].append(item)
    # Repeated selection of one physical path is not a second copy.
    groups = [
        {"sha256": digest, "copies": copies}
        for digest, copies in duplicates.items()
        if len({item["path"] for item in copies}) > 1
    ]
    manifest_reports = []
    for path in manifests:
        cases = []
        try:
            for row in read_manifest(path):
                declared = {}
                for field in PATH_FIELDS:
                    if row.get(field):
                        selected = within(path.parent, row[field])
                        declared[field] = {"path": str(selected), "available": regular(selected)}
                matches = [
                    item
                    for item in files
                    if item["kind"] == "audio" and Path(item["path"]).stem == row["id"]
                ]
                cases.append(
                    {
                        "case_id": row["id"],
                        "declared_paths": declared,
                        "audio_filename_matches": matches,
                        "reference_kind": "source_script",
                        "speech_verified": False,
                    }
                )
            manifest_reports.append({"path": str(path), "cases": cases})
        except (OSError, ValueError) as exc:
            errors.append({"path": str(path), "error": str(exc)})
    return {
        "schema": "homex-evidence-inventory/1",
        "files": files,
        "skipped": skipped,
        "errors": errors,
        "duplicate_hashes": groups,
        "manifests": manifest_reports,
        "policy": "Filename matches and byte duplicates do not merge cases or verify speech",
        "total_selected_bytes": sum(item["bytes"] for item in files),
    }


def write_exclusive(path: Path, payload: dict) -> None:
    """Publish a fully written JSON atomically; link refuses any existing output."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent) as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
        os.link(stream.name, path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        action="append",
        default=[],
        metavar="GROUP=PATH",
        help="Corpus/artifact root; repeatable; excludes private/cache trees",
    )
    for name in ("model", "wheel", "catalog", "config", "reference"):
        parser.add_argument(
            f"--{name}",
            type=Path,
            action="append",
            default=[],
            help="Explicit safe file/directory to hash; repeatable; no .env",
        )
    parser.add_argument(
        "--manifest",
        type=Path,
        action="append",
        default=[],
        help="CSV manifest to reconcile against selected audio; repeatable",
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="New JSON file outside input roots"
    )
    args = parser.parse_args(argv)
    if args.output.exists() or args.output.is_symlink():
        raise FileExistsError(args.output)
    roots = []
    for value in args.root:
        group, separator, raw = value.partition("=")
        if not separator or not group or not raw:
            parser.error("--root requires GROUP=PATH")
        roots.append((group, Path(raw)))
    explicit = [
        (name, path)
        for name in ("model", "wheel", "catalog", "config", "reference")
        for path in getattr(args, name)
    ]
    for _, path in [*roots, *explicit]:
        if path.is_dir() and args.output.resolve().is_relative_to(path.resolve()):
            raise ValueError("Output must be outside input roots")
    result = build_inventory(roots, manifests=args.manifest, explicit=explicit)
    write_exclusive(args.output, result)
    return int(bool(result["errors"] or result["skipped"]))


if __name__ == "__main__":
    raise SystemExit(main())

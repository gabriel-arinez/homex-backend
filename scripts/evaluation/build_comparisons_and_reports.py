#!/usr/bin/env python3
"""Compare explicit full-record JSONL streams without inventing ground truth."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


def read_records(paths: list[Path], label: str, kind: str) -> list[dict]:
    """Retain every occurrence, including repeated cases and original payloads."""
    records = []
    for path in paths:
        path = path.resolve(strict=True)
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        for line_number, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not any(
                key in row
                for key in ("resultado_nlp", "proyeccion_backend", "errors", "error_fatal")
            ):
                raise ValueError(f"{path}:{line_number}: expected full evaluation record")
            case_id = row.get("case_id", row.get("id"))
            capture_id = row.get("capture_id")
            if any(
                value is not None and not isinstance(value, str) for value in (case_id, capture_id)
            ):
                raise ValueError(f"{path}:{line_number}: identities must be strings or null")
            records.append(
                {
                    "case_id": case_id,
                    "capture_id": capture_id,
                    "evaluation_id": row.get("evaluation_id"),
                    "provenance": {
                        "label": label,
                        "evaluation_kind": kind,
                        "input_file": str(path),
                        "line_number": line_number,
                        "sha256": digest,
                    },
                    "source_record": row,
                }
            )
    return records


def stage_errors(row: dict) -> list:
    errors = list(row.get("errors") or [])
    for key in ("error_fatal", "error_asr", "error_nlp", "error_proyeccion"):
        if row.get(key):
            errors.append({"stage": key, "error": row[key]})
    nlp = row.get("resultado_nlp") or {}
    if nlp.get("status") == "ERROR" and not nlp.get("error"):
        errors.append({"stage": "nlp", "error": "NLP status ERROR"})
    if nlp.get("error"):
        errors.append({"stage": "nlp", "error": nlp["error"]})
    # The original evaluator silently substituted a raw-model result after this note.
    note = ((row.get("asr") or {}).get("asr_service_meta") or {}).get("asr_service_note")
    if note:
        errors.append({"stage": "asr_service", "error": note, "fallback_disclosed": True})
    return errors


def observation(record: dict) -> dict:
    row = record["source_record"]
    nlp = row.get("resultado_nlp")
    projection = row.get("proyeccion_backend")
    errors = stage_errors(row)
    status = (nlp or {}).get("status")
    abstention = status == "NO_PROPOSAL"
    proposal = (nlp or {}).get("item_proposal")
    return {
        "recognized_type": (proposal or {}).get("furniture_type_candidate"),
        "catalog_type": ((projection or {}).get("especificacion") or {}).get("tipo_mueble"),
        "item_proposal": proposal,
        "projection": projection,
        "stage_errors": errors,
        "no_proposal": abstention,
        "nlp_state": "error"
        if errors or status == "ERROR"
        else ("abstention" if abstention else "available" if nlp else "missing"),
        "projection_state": "error"
        if errors
        else ("abstention" if abstention else "available" if projection else "missing"),
    }


def entities(record: dict, side: str) -> list[dict]:
    row = record["source_record"]
    result = []
    for kind, values in (
        ("candidate", (row.get("resultado_nlp") or {}).get("candidates") or []),
        ("pending", (row.get("proyeccion_backend") or {}).get("pendientes") or []),
    ):
        for index, entity in enumerate(values):
            # Same envelope convention as run_eval_a_b: never spread source fields.
            result.append(
                {
                    "side": side,
                    "case_id": record["case_id"],
                    "capture_id": record["capture_id"],
                    "evaluation_id": record["evaluation_id"],
                    "provenance": record["provenance"],
                    "entity_index": index,
                    "entity_kind": kind,
                    "candidate_id": entity.get("candidate_id", entity.get("id"))
                    if kind == "candidate"
                    else None,
                    "pending_id": entity.get("pending_id", entity.get("id"))
                    if kind == "pending"
                    else None,
                    "source_entity": entity,
                }
            )
    return result


def operational(records: list[dict], exported: list[dict]) -> dict:
    observations = [observation(record) for record in records]
    pending = [item["source_entity"] for item in exported if item["entity_kind"] == "pending"]
    return {
        "records": len(records),
        "records_with_stage_errors": sum(bool(item["stage_errors"]) for item in observations),
        "stage_errors": [
            {"provenance": record["provenance"], "errors": item["stage_errors"]}
            for record, item in zip(records, observations)
            if item["stage_errors"]
        ],
        "no_proposal_records": sum(item["no_proposal"] for item in observations),
        "nlp_states": dict(Counter(item["nlp_state"] for item in observations)),
        "projection_states": dict(Counter(item["projection_state"] for item in observations)),
        "candidates": sum(item["entity_kind"] == "candidate" for item in exported),
        "pending": len(pending),
        "blocking_pending": sum(bool(item.get("bloqueante")) for item in pending),
        "pending_without_evidence": sum(
            not item.get("evidencias") and not item.get("fragmento") for item in pending
        ),
    }


def compare(left: list[dict], right: list[dict]) -> dict:
    """Pair only unique case/capture keys; repeated keys stay explicitly ambiguous."""
    grouped = [defaultdict(list), defaultdict(list)]
    for groups, records in zip(grouped, (left, right)):
        for record in records:
            groups[(record["case_id"], record["capture_id"])].append(record)
    comparisons = []
    for key in sorted(set(grouped[0]) | set(grouped[1]), key=repr):
        a, b = (groups.get(key, []) for groups in grouped)
        paired = bool(key[0]) and len(a) == len(b) == 1
        state = "paired" if paired else "ambiguous" if len(a) > 1 or len(b) > 1 else "unpaired"
        fields = {}
        if paired:
            observations = [observation(a[0]), observation(b[0])]
            for field in ("recognized_type", "catalog_type", "item_proposal", "projection"):
                values = [item[field] for item in observations]
                stage = (
                    "projection_state" if field in ("catalog_type", "projection") else "nlp_state"
                )
                available = all(item[stage] == "available" for item in observations) and all(
                    value is not None for value in values
                )
                fields[field] = {
                    "left": values[0],
                    "right": values[1],
                    "agreement": ("equal" if values[0] == values[1] else "different")
                    if available
                    else "unknown",
                }
        comparisons.append(
            {
                "case_id": key[0],
                "capture_id": key[1],
                "pairing": state,
                "left": a,
                "right": b,
                "fields": fields,
            }
        )
    exported = [
        entities(record, side)
        for side, records in (("left", left), ("right", right))
        for record in records
    ]
    flat = [entity for group in exported for entity in group]
    return {
        "schema": "homex-evaluation-comparison/1",
        "scoring": {
            "status": "unscored",
            "accuracy": None,
            "wer": None,
            "reason": (
                "No aligned verified field annotations; scripts are not verified spoken truth."
            ),
            "acoustic_reference_alignment": "not assessed; no acoustic reference consumed",
        },
        "pairing_counts": dict(Counter(item["pairing"] for item in comparisons)),
        "operational_observations": {
            side: operational(records, [item for item in flat if item["side"] == side])
            for side, records in (("left", left), ("right", right))
        },
        "comparisons": comparisons,
        "entities": flat,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for side in ("left", "right"):
        parser.add_argument(
            f"--{side}",
            type=Path,
            action="append",
            required=True,
            help="Full-record JSONL; repeat to include more streams",
        )
        parser.add_argument(
            f"--{side}-label", required=True, help="Explicit experiment/stream provenance label"
        )
        parser.add_argument(
            f"--{side}-kind", required=True, choices=("original", "corrected", "new")
        )
    parser.add_argument(
        "--output-dir", type=Path, required=True, help="New directory only; never overwritten"
    )
    args = parser.parse_args(argv)
    try:
        left = read_records(args.left, args.left_label, args.left_kind)
        right = read_records(args.right, args.right_label, args.right_kind)
        result = compare(left, right)
        args.output_dir.mkdir(parents=False, exist_ok=False)
        (args.output_dir / "comparison.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (args.output_dir / "REPORT.md").write_text(
            "# Evaluation comparison: unscored\n\n"
            "Operational observations and cross-stream agreement are NOT precision or accuracy.\n"
            "Proposal generation and fewer pending items do not establish correctness.\n"
            "Missing/error/abstention fields are unknown, never successful matches.\n"
            "Recognized type words and catalog identifiers are compared separately.\n"
            "Source scripts are not verified speech; no WER is calculated.\n"
            "No acoustic reference is aligned or used to replace prices.\n\n"
            "See comparison.json for complete records, entities, provenance "
            "and operational counts.\n",
            encoding="utf-8",
        )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Comparison failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

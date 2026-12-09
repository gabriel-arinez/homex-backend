"""Comparison regressions using the archived full-record field shapes."""

import hashlib
import json

import pytest


@pytest.fixture(autouse=True)
def catalogo_estructural():
    pass


@pytest.fixture(autouse=True)
def transiciones_pedido():
    pass


def archived(case="case", **extra):
    return {
        "id": case,
        "resultado_nlp": {
            "status": "REQUIRES_REVIEW",
            "item_proposal": {"furniture_type_candidate": "mesa", "observations": "Keep this"},
            "candidates": [{"candidate_id": "c1", "id": "legacy", "case_id": "bad"}],
        },
        "proyeccion_backend": {
            "especificacion": {"tipo_mueble": 12, "observaciones": "Technical detail"},
            "pendientes": [{"id": "p1", "case_id": "bad", "evidencias": ["c1"]}],
        },
        **extra,
    }


def test_old_paths_and_flattening_are_not_the_record_contract():
    row = archived()
    old_type = ((row.get("proyeccion_backend") or {}).get("mueble") or {}).get("tipo_nombre") or (
        (row.get("resultado_nlp") or {}).get("proposal") or {}
    ).get("furniture_type")
    assert old_type is None
    from scripts.evaluation import build_comparisons_and_reports as tool

    assert tool.observation({"source_record": row})["recognized_type"] == "mesa"


def test_actual_paths_identity_and_whole_payload(tmp_path):
    from scripts.evaluation import build_comparisons_and_reports as tool

    path = tmp_path / "records.jsonl"
    row = archived(capture_id="capture", evaluation_id="evaluation")
    path.write_text(json.dumps(row) + "\n")
    records = tool.read_records([path], "baseline", "original")
    result = tool.compare(records, records)
    pair = result["comparisons"][0]
    assert pair["fields"]["recognized_type"] == {
        "left": "mesa",
        "right": "mesa",
        "agreement": "equal",
    }
    assert pair["fields"]["catalog_type"]["left"] == 12
    assert pair["fields"]["item_proposal"]["left"] == row["resultado_nlp"]["item_proposal"]
    assert pair["fields"]["projection"]["left"] == row["proyeccion_backend"]
    entity = result["entities"][0]
    assert entity["case_id"] == "case"
    assert entity["capture_id"] == "capture"
    assert entity["candidate_id"] == "c1"
    assert entity["pending_id"] is None
    assert entity["source_entity"] == row["resultado_nlp"]["candidates"][0]
    pending = next(e for e in result["entities"] if e["pending_id"])
    assert pending["pending_id"] == "p1"
    assert pending["source_entity"]["case_id"] == "bad"
    assert records[0]["source_record"] == row
    assert records[0]["provenance"]["line_number"] == 1
    assert records[0]["provenance"]["evaluation_kind"] == "original"
    assert records[0]["provenance"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_old_flattened_ids_overwrite_parent_identity():
    pending = archived()["proyeccion_backend"]["pendientes"][0]
    old_export = {"id": "case", **pending}
    assert old_export["id"] == "p1"
    from scripts.evaluation import build_comparisons_and_reports as tool

    record = {
        "case_id": "case",
        "capture_id": None,
        "evaluation_id": None,
        "provenance": {},
        "source_record": archived(),
    }
    assert tool.entities(record, "left")[1]["case_id"] == "case"


def loaded(tmp_path, rows, name="input"):
    from scripts.evaluation import build_comparisons_and_reports as tool

    path = tmp_path / f"{name}.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    return tool.read_records([path], name, "corrected")


def test_missing_abstention_and_failed_stages_never_match(tmp_path):
    from scripts.evaluation import build_comparisons_and_reports as tool

    rows = [
        {"case_id": "missing", "resultado_nlp": None, "proyeccion_backend": None},
        {"case_id": "abstain", "resultado_nlp": {"status": "NO_PROPOSAL", "item_proposal": None}},
        archived("failed", errors=[{"stage": "projection", "message": "Unavailable"}]),
        archived("legacy-error", error_proyeccion="Failed"),
    ]
    records = loaded(tmp_path, rows)
    result = tool.compare(records, records)
    assert all(
        field["agreement"] == "unknown"
        for pair in result["comparisons"]
        for field in pair["fields"].values()
    )
    stats = result["operational_observations"]["left"]
    assert stats["records_with_stage_errors"] == 2
    assert stats["no_proposal_records"] == 1
    assert stats["projection_states"] == {"missing": 1, "abstention": 1, "error": 2}
    assert stats["stage_errors"][0]["errors"] == rows[2]["errors"]
    assert result["scoring"] == {
        "status": "unscored",
        "accuracy": None,
        "wer": None,
        "reason": "No aligned verified field annotations; scripts are not verified spoken truth.",
        "acoustic_reference_alignment": "not assessed; no acoustic reference consumed",
    }


def test_duplicates_unpaired_captures_and_provenance_remain_complete(tmp_path):
    from scripts.evaluation import build_comparisons_and_reports as tool

    a = loaded(
        tmp_path,
        [
            archived("duplicate"),
            archived("duplicate"),
            archived("paired", capture_id="cap"),
            archived("only-left"),
        ],
    )
    b = loaded(
        tmp_path,
        [
            archived("duplicate"),
            archived("paired", capture_id="cap"),
            archived("paired", capture_id="other"),
            archived("only-right"),
        ],
        "right",
    )
    result = tool.compare(a, b)
    assert result["pairing_counts"] == {"ambiguous": 1, "unpaired": 3, "paired": 1}
    duplicate = next(pair for pair in result["comparisons"] if pair["case_id"] == "duplicate")
    assert duplicate["fields"] == {}
    assert [r["provenance"]["line_number"] for r in duplicate["left"]] == [1, 2]
    assert all(r["capture_id"] is None for r in duplicate["left"])
    assert duplicate["right"][0]["provenance"]["label"] == "right"
    assert len(result["entities"]) == 16


def test_type_representations_and_full_proposal_changes_are_separate(tmp_path):
    from scripts.evaluation import build_comparisons_and_reports as tool

    a = archived()
    b = archived()
    b["resultado_nlp"]["item_proposal"]["observations"] = "Changed detail"
    b["proyeccion_backend"]["especificacion"]["tipo_mueble"] = "mesa"
    result = tool.compare(loaded(tmp_path, [a]), loaded(tmp_path, [b], "right"))
    fields = result["comparisons"][0]["fields"]
    assert fields["recognized_type"]["agreement"] == "equal"
    assert fields["catalog_type"] == {"left": 12, "right": "mesa", "agreement": "different"}
    assert fields["item_proposal"]["agreement"] == "different"
    assert fields["projection"]["agreement"] == "different"
    assert result["operational_observations"]["left"]["pending_without_evidence"] == 0
    assert result["operational_observations"]["left"]["pending"] == 1


def test_cli_exclusive_import_safe_and_arbitrary_counts(tmp_path):
    import subprocess
    import sys

    from scripts.evaluation import build_comparisons_and_reports as tool

    for count in (0, 3, 38, 120):
        loaded(tmp_path, [archived(f"case-{index}") for index in range(count)])
        output = tmp_path / f"output-{count}"
        args = [
            "--left",
            str(tmp_path / "input.jsonl"),
            "--right",
            str(tmp_path / "input.jsonl"),
            "--left-label",
            "old",
            "--right-label",
            "experiment",
            "--left-kind",
            "original",
            "--right-kind",
            "new",
            "--output-dir",
            str(output),
        ]
        assert tool.main(args) == 0
        result = json.loads((output / "comparison.json").read_text())
        assert result["pairing_counts"] == ({"paired": count} if count else {})
        before = (output / "comparison.json").read_bytes()
        with pytest.raises(SystemExit) as error:
            tool.main(args)
        assert error.value.code == 1
        assert (output / "comparison.json").read_bytes() == before
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from scripts.evaluation import build_comparisons_and_reports; "
            "assert 'django' not in sys.modules; assert 'faster_whisper' not in sys.modules",
        ],
        capture_output=True,
        text=True,
    )
    assert (probe.returncode, probe.stdout, probe.stderr) == (0, "", "")
    help_result = subprocess.run(
        [sys.executable, tool.__file__, "--help"], capture_output=True, text=True
    )
    assert help_result.returncode == 0
    assert "--left-kind" in help_result.stdout


def test_flattened_exports_are_rejected_and_fallback_note_is_disclosed(tmp_path):
    from scripts.evaluation import build_comparisons_and_reports as tool

    with pytest.raises(ValueError, match="full evaluation record"):
        loaded(tmp_path, [{"id": "pending-id", "codigo": "OLD_FLATTENED"}])
    row = archived(asr={"asr_service_meta": {"asr_service_note": "No transcribe_file"}})
    assert tool.stage_errors(row) == [
        {"stage": "asr_service", "error": "No transcribe_file", "fallback_disclosed": True}
    ]


def test_explicit_nlp_error_status_and_empty_stages_are_unknown(tmp_path):
    from scripts.evaluation import build_comparisons_and_reports as tool

    rows = [
        {"case_id": "error", "resultado_nlp": {"status": "ERROR"}},
        {"case_id": "empty", "resultado_nlp": {}, "proyeccion_backend": {}},
    ]
    records = loaded(tmp_path, rows)
    result = tool.compare(records, records)
    assert result["operational_observations"]["left"]["records_with_stage_errors"] == 1
    assert tool.observation(records[1])["projection_state"] == "missing"
    assert all(
        field["agreement"] == "unknown"
        for pair in result["comparisons"]
        for field in pair["fields"].values()
    )

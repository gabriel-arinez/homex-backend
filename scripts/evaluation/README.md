# Evaluate effective ASR without changing the baseline

Use this corrected runner for a **new output directory**. The archived evaluator and
its original results remain untouched. This tool evaluates ASR → NLP → projection
and reference text → NLP → projection separately; it does not measure the full
capture/ingestion workflow or prove corpus/model completeness.

## Run

From the backend repository with its configured environment and installed dependencies:

```bash
python scripts/evaluation/run_eval_a_b.py \
  --manifest /path/to/ingestion/manifiesto.csv \
  --audio-dir /path/to/audio \
  --ingestion-dir /path/to/ingestion \
  --output-dir /path/to/results/corrected-run-001 \
  --evaluation-kind corrected \
  --repo /path/to/homex-nlp --repo /path/to/homex-frontend
```

Use `--evaluation-kind new` for later experiments and a different directory every
time. `--audio-extension .wav` selects WAV instead of the default AAC. The manifest
requires `id` and `ruta_guion`; case IDs must be unique. An optional `capture_id`
column preserves the explicit source capture; absent or empty values remain null. `--help` requires no Django
or model initialization. Run from an importable backend environment (`PYTHONPATH=.`
when necessary).

## Evidence and failure policy

- Each audio goes through canonical `construir_servicio_asr().transcribe()`, without
  preconversion, private model calls, or reference/raw-model fallback. A temporary
  byte-for-byte copy retains the suffix: the service deletes its input, so passing
  original corpus files would destroy evidence.
- The canonical service validates that copy. `text_original` is sent unchanged to
  `AdaptadorNLP.extraer`; `proyectar` owns backend projection. The complete effective
  ASR result is exported, including real segments, latency and model version. No
  confidence or probability is synthesized when the service does not supply it.
- Stage failures appear in each record's `errors`; ASR failures never invoke NLP.
  Reference-text evaluation is a separately identified stream, not ASR recovery.
  The process exits `1` if any record/control stage failed, `0` otherwise. Startup
  failures raise explicitly; partial output is not a completed evaluation.
- `case_id` identifies the corpus case; a fresh `evaluation_id` identifies each
  evaluation record and supplies NLP `solicitud_id`. `capture_id` is only the
  explicit source capture, otherwise null; no capture identity is fabricated.
  Audio and reference evaluations have distinct evaluation IDs even for one case.
- Existing `candidate_id` is preserved; pending source `id` maps to `pending_id`
  (an existing `pending_id` takes precedence). Legacy candidate `id` is supported
  only when `candidate_id` is absent. Full entity payloads are retained under
  `source_entity`, including conflicting fields. Flattened payloads cannot overwrite
  parent identity. Original entity IDs are not rewritten or claimed globally unique.
- Environment metadata records the full backend commit SHA and porcelain dirty
  status; repeat `--repo` for every other participating repository. A dirty tree
  is disclosed, not represented as the commit alone. The run classification is
  metadata, not a claim that archived original results have been revalidated.
- The original nine diagnostic controls are retained. Full records retain NLP
  warnings and backend projections; flattened exports contain candidates/pending
  items. Old summary CSVs are not recreated or compared by this tool.

## Deterministic verification

```bash
DJANGO_SECRET_KEY=evaluation-test-only \
DATABASE_URL=postgresql://unused:unused@127.0.0.1:1/unused \
PYTHONPATH=. python -m pytest tests/test_integral_evaluation.py -q
```

Tests disable inherited database fixtures and use the installed `AsrService` with
synthetic WAV and fake transcriber segments. No ASR model, database or production
service is started. Real acoustic quality requires a separate controlled run.

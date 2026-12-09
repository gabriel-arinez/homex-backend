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

## Historical manifest adapter

The runner accepts UTF-8 BOM and semicolon historical manifests as well as the
existing comma-delimited lote02 schema. Select nested original audio explicitly;
there is no silent WAV/AAC switch:

```bash
python scripts/evaluation/run_eval_a_b.py \
  --manifest /path/to/historical/manifiesto.csv \
  --audio-dir /path/to/historical \
  --audio-path-field ruta_audio_esperada \
  --ingestion-dir /path/to/historical \
  --references /path/to/historical/referencias/guiones_referencia_pregrabacion.jsonl \
  --output-dir /path/to/results/historical-corrected-001 \
  --evaluation-kind corrected
```

`--audio-path-field ruta_audio_compatible_asr` instead selects the declared WAV;
missing WAV remains an ASR failure even when AAC is available. Without that option,
the existing flat `<case_id><audio-extension>` lookup remains unchanged. A selected
column must exist and paths must stay within the declared audio root.

`ruta_guion` remains authoritative when present. Historical rows without it require
explicit `--references` JSONL containing `id` and `guion`; the tool never guesses a
script location from category labels. Both are **source scripts**, exported with
`speech_verified: false`, not human-verified spoken transcripts or GOLD. Historical
`estado` fields and prior model outputs do not establish listening verification.

## Inventory declared evidence before an expensive run

`inventory_inputs.py` uses only the standard library. It hashes selected regular
files without running ASR/NLP, Django, conversion, or services. Choose roots first;
no default root scan occurs. Output must be a new JSON file in an existing directory
outside the input roots:

```bash
python scripts/evaluation/inventory_inputs.py \
  --root historical=/path/to/historical-corpus \
  --root lote02=/path/to/lote02-audio \
  --manifest /path/to/historical-corpus/manifiesto.csv \
  --manifest /path/to/lote02-ingestion/manifiesto.csv \
  --reference /path/to/historical-corpus/referencias \
  --model /path/to/regular-model-files \
  --wheel /path/to/package.whl \
  --catalog /path/to/catalog.json \
  --config /path/to/safe-model-config.json \
  --output /path/to/results/input-inventory-001.json
```

- Repeat every input option as needed. Root selections hash audio, text references,
  scripts and listed configuration/model/package extensions; explicit single files
  may have other extensions. Manifest files are hashed automatically.
- Every hashed selection retains its group, root, path, byte size and SHA-256.
  Hash duplicates retain every path: they are copies, **not merged corpus cases**.
  Repeated selection of the same path alone is not reported as duplicate copies.
- Each manifest stays independently scoped. Every ID reports declared paths relative
  to its manifest directory, their availability, and matching audio filenames across
  selected roots. Filename matches are discovery only, not proof of association.
  Missing WAV is reported independently of available AAC. No audio is synthesized.
- Hidden credential/environment locations, private key extensions, dependency/cache
  trees and `.git` are excluded. Do not supply credential-bearing configuration.
  Safe config/catalog files are hashed, not exported as plaintext.
- Symlinks are **not followed**. HuggingFace snapshots may therefore report skipped
  model symlinks; explicitly select the resolved regular files/blobs instead. Missing
  paths, symlinks and unreadable/changed inputs remain visible as skipped/errors.
- JSON publication is atomic and exclusive. Existing output is never overwritten.
  Exit `1` means errors or skipped selected files; missing manifest-declared audio
  is recorded in the reconciliation even when the inventory itself exits `0`.
- `total_selected_bytes` counts selections, including the same file selected under
  multiple roles; it is not deduplicated disk usage. No acoustic accuracy or complete
  machine-wide coverage is claimed by an inventory.

## Compare full records without inventing accuracy

The stdlib-only comparison CLI reads **explicit JSONL inputs**, not archived flattened
exports (whose spread `id` may have replaced the corpus identity). Keep the original,
corrected and new experiment labels distinct:

```bash
python scripts/evaluation/build_comparisons_and_reports.py \
  --left /path/to/original/01_AUDIO_REAL/resultados_completos.jsonl \
  --left-label original-audio --left-kind original \
  --right /path/to/corrected/01_AUDIO_REAL/resultados_completos.jsonl \
  --right-label corrected-audio --right-kind corrected \
  --output-dir /path/to/results/comparison-001
```

Repeat `--left` or `--right` to include additional full-record files. A case/capture
key pairs only when unique on each side; repeated experiments remain ambiguous
rather than being overwritten. Null captures stay null. Different explicit captures
are unpaired. Pairing is input alignment, not proof that the same speech was used.
Every record retains its file, physical line number, file SHA-256, label, declared
kind and complete source payload. Labels describe provenance, not revalidation.

`comparison.json` preserves full proposals, projections, observations and separate
candidate/pending identity envelopes. Recognized type comes from
`resultado_nlp.item_proposal.furniture_type_candidate`; available catalog identity
comes from `proyeccion_backend.especificacion.tipo_mueble`. These are **different
representations**, never fallback alternatives. Proposal agreement uses the complete
`item_proposal`, not the nonexistent `resultado_nlp.proposal`. No category is created.

Stage failures, disclosed original ASR fallback, abstentions (`NO_PROPOSAL`), missing
stages and pending/evidence counts are operational observations, not precision.
Agreement requires both non-null fields and available stages; null/null is unknown.
Without aligned verified annotations, accuracy and WER remain unscored. Scripts are
not verified speech. The separate human-confirmed price-fragment reference is **not
consumed or aligned** by this tool: no price replacement, capture-wide GOLD, or
case-ID-only scoring occurs. Both streams and all unrelated fields remain unscored.
Output requires a new directory with an existing parent; no baseline is overwritten.
`--help` and importing the module do not load Django or ASR models.

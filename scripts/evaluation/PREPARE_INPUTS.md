# Prepare declared inputs for the real ASR service

Preparation creates a new, traceable derivative corpus. It never changes source
recordings or substitutes script text for ASR output. Missing compatible files fail
unless `--recover-missing` is explicitly selected; recovery is not a runtime fallback.

## Run locally

```sh
python -m scripts.evaluation.prepare_service_inputs \
  --spec /path/to/corpora.json --output-dir /new/evaluation-inputs \
  --recover-missing --ffmpeg /usr/bin/ffmpeg
```

The JSON file is a nonempty list of explicit mappings:

```json
[{
  "manifest": "/corpus/manifest.csv",
  "script_root": "/corpus",
  "references": "/corpus/references.jsonl",
  "audio_root": "/compatible",
  "audio_field": "ruta_wav",
  "original_root": "/originals",
  "original_field": "ruta_aac"
}]
```

Omit `references` when script paths exist in the manifest. Omit an audio path field
only when the respective explicit root contains flat `<id>.wav` or `<id>.aac` files.
Relative path columns resolve against their declared root, not a guessed directory.
No `capture_id` is invented when the source manifest has none.

`preparation.json` retains source/derivative/script/manifest hashes, original identities,
explicit conversion command, converter hash and conversion diagnostics. Existing WAVs
are copied unchanged; missing WAVs are explicitly converted to mono PCM16/16kHz in
the new output only. The WAV format is checked before completing the manifest.
A materialization error retains a failed report, never a successful manifest. Refuse
existing output directories; fix input declarations and choose a new output path.

Feed the resulting `manifest.csv`, script root and `ruta_wav` audio field to the
canonical evaluator. Script references remain unverified speech. Numeric reference
correction, acoustic confidence calibration and semantic accuracy scoring are outside
this preparation command. Real service validation still applies to every prepared file.

# Consume the contextual color-choice candidate

The local evaluation candidate pins homex-nlp 0.1.38 and rules
`prf04-rules-context-8-color-choice`. This is not a production rollout.

The adapter admission guard, dependency source, lock, identity checks and vendored
wheel select the same release. Historical wheels and saved result payloads remain
unchanged; no data migration or historical decision rewrite is introduced.

Verify locally with `uv lock --offline --check` and
`sha256sum --check vendor/homex_nlp-0.1.38.sha256`.
Only the isolated candidate environment was updated from the local wheel.
No Docker, deployment configuration or production environment was changed.

Choice punctuation and independent service negation no longer generate contradictory
unknown-color evidence in the covered cases. This does not implement general clause
segmentation, service-condition projection or a complete color-combination grammar.

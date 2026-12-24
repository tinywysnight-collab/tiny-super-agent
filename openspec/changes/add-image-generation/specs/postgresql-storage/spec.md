# Spec Delta

## ADDED Requirements

### Requirement: Pin image model bindings and deduplicate generated thread images safely

`Store.initialize_schema()` SHALL idempotently enforce role-aware `thread_files.size_bytes` limits (`<= 5 MiB` upload, `<= 15 MiB` generated/export), persist `model_connection_revisions.kind`, `version_reasoning_policy.image_connection` / `max_image_calls`, `runs.image_calls_reserved`, and `run_model_bindings(stage='image_gen')`, keep DB sessions idle during Gemini HTTP waits, and commit image artifacts with `runs.active_checkpoint_ref` under pre-commit lease fencing.

#### Scenario: Upgrade thread_files size checks idempotently and keep database sessions idle during Gemini image calls

- **WHEN** `Store.initialize_schema()` runs twice on an existing workspace schema containing `upload`, `generated`, and `export` rows, and a Worker executes a held `generate_image` call while concurrent tasks poll the queue and an administrator edits the image connection's rates mid-run
- **THEN** both schema initialization passes succeed without rewriting existing rows, `upload` inserts over `5 MiB` fail constraint checks while `generated`/`export` inserts up to `15 MiB` succeed, `run_model_bindings` preserves the Run's pinned `stage = 'image_gen'` revision across mid-run edits, and zero pooled PostgreSQL sessions remain `idle in transaction` while the Gemini HTTP request is in flight.

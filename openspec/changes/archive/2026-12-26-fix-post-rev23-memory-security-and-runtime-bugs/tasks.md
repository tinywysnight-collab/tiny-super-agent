# Tasks

Manual end-to-end acceptance cases are documented in [testcases.md](testcases.md) (`P23-01` through `P23-05`).

## 1. Memory Privacy, Private-to-Shared Transition Guards, and Canonical Admin ACLs

- [x] 1.1 Update `src/agentos/memory.py`, `src/agentos/context_tools.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, and `src/agentos/deep_model.py` to enforce `effective_task_members` / `delegation_links` in `is_private_single_user_thread`, re-verify live thread privacy on `/memory/user/` operations, strip `<agent_memory>` from `trace_payloads.input_delta`, filter `memory_contents` and mask retained checkpoint `/memory/user/` `ToolMessage`s after private-to-shared transitions, neutralize `</agent_memory>` / HTML comments, unify `_resolve_memory_context` with `channels.is_workspace_admin` and private-thread write rules, and intersect `search_history(scope="my_threads"|"all")` across all effective thread members (restricting Channel threads to `current_task_id`); verify privacy and ACL regression tests in `tests/test_post_rev23_bugfixes.py` (`P23-01`, `P23-02`).

## 2. Secret Redaction, Gzip Bomb Defense, Native OpenAI Embeddings, and Pooled Transport Lifecycle

- [x] 2.1 Update `src/agentos/memory.py`, `src/agentos/decision_model.py`, `src/agentos/redaction.py`, and `src/agentos/api.py` to redact `tasks.title` and `messages.text` (and restrict to settled/consumed Runs) before embedding or indexing `message_search_index`, add `"input"` to `_ECHOED_DICT_CONTAINER_KEYS`, enforce `Accept-Encoding: identity` and reject compressed `Content-Encoding` responses in `_DecisionSdkTransport`, delegate OpenAI `/embeddings` to `openai.AsyncOpenAI`, replace `wcmatch` with `deepagents` `_glob_search_files`, attach a shared `app.state` `httpx.AsyncClient` for `/api/memory/*`, and close `_ModelRoutingTransport` pools when `http=None`; verify redaction, gzip-bomb rejection, and transport lifecycle tests in `tests/test_post_rev23_bugfixes.py` (`P23-02`, `P23-03`).

## 3. Lease-Fenced Atomic `/memory/` & `apply_patch`, Backfill/Pagination, and Lock Ordering

- [x] 3.1 Update `src/agentos/memory.py`, `src/agentos/apply_patch_tool.py`, `src/agentos/context_tools.py`, `src/agentos/shared_store.py`, and `src/agentos/image_generation.py` to enforce Run lease fencing (`_lock_and_check_lease`), `pg_advisory_xact_lock` + `ORDER BY key ASC` scope quota locking, `allow_overwrite` and NUL-byte checks, all-or-nothing atomic `/memory/` + `/shared/` `apply_patch` commits, non-starving metered message backfill and deterministic multi-page `search_history` pagination (`<= 200` hits), `ListNamespacesOp` match/depth filtering, and `tasks -> runs` lock ordering in `generate_image`; verify concurrency, atomicity, pagination, and lock-order tests in `tests/test_post_rev23_bugfixes.py` (`P23-02`, `P23-04`).

## 4. `DM-9` SDK Schema, Decision Hygiene, Frontend `#memory` / `#models` Races, and Helm Parity

- [x] 4.1 Update `src/agentos/memory.py`, `src/agentos/decision_model.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/runtime.py`, `src/agentos/channels.py`, `src/agentos/static/workspace.js`, `src/agentos/static/index.html`, and `deploy/helm/agentos/templates/_helpers.tpl` to fix `DM-9` `google.genai` `instructions`/`criteria` schema and file-write/HITL/user-message guards, include `questions` bytes in `decision_model` `est_input`, fix `DM-8` Turn-2+ fallback skill-hint leakage and `DM-1b` Turn-2+ `eager_tools` KV-cache stability, enrich `DM-5`/`DM-6` context and bound `DM-1a`/`DM-2a`/`DM-7`, add `#memory` async Agent-switch/delete/clear race guards and `#models` kind-switch prefill cleanup, and pass `AGENTOS_PLUGIN_ADMIN` to managed Worker Helm containers; verify end-to-end HTTP `DM-9`, UI, and Helm tests in `tests/test_post_rev23_bugfixes.py` and `tests/test_kubernetes.py` (`P23-04`, `P23-05`).

## 5. Full-Suite Integration Verification

- [x] 5.1 Register `tests/test_post_rev23_bugfixes.py` in `tests/qa_catalog.py`, run `ruff check`, `mypy --strict src/`, `uv run python scripts/qa.py full`, `openspec validate --all --strict`, and `uv build --wheel --offline`, and verify zero regressions across all 8 QA domains (`P23-01`..`P23-05`).

## Workflow follow-up

- Verify the completed bugfixes against all planned scenarios, publish `testcases/fix-post-rev23-memory-security-and-runtime-bugs.md` in `testcases/README.md`, sync delta specs, archive the change, deploy **Helm Revision 24** to `minikube` `dev`, and refresh the code review & benchmark HTML report.

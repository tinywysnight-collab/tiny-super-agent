# Proposal

## Why

Across 41 archived OpenSpec changes—culminating in `replace-specialist-delegation-with-mention-wait`, `refactor-native-deepagent-runtime`, and `slim-model-fenced-saver-and-store-modules`—AgentOS retired configurable workspace specialist subagents, per-Agent Watchdog overrides, partial-report usage labels, and SQLite import tooling while deleting early `PRD.md` and `ARCHITECTURE.md` documents. Most main specs already reflect the current baseline, but several untouched scenarios, purpose summaries, top-level guides, and root-level review handoff files still carry retired terminology or clean-checkout link/ignore pitfalls that can mislead engineers and coding agents reading the repository baseline.

## What Changes

- Reconcile residual terminology and role/binding precision in main OpenSpec specifications without altering runtime or API behavior:
  - Replace leftover workspace specialist wording in `task-conversations`, `http-mcp-connections`, and `agent-context` with the active built-in `general-purpose` helper (`task`) and multi-Agent `mention_agent` peer consultation semantics—explicitly distinguishing new-turn model binding from preserved `run_model_bindings` when resuming a caller parked on `mention_agent(wait=true)` or executing a pre-snapshotted stage work item—while keeping historical read-only record compatibility intact.
  - Align the PostgreSQL transient contention scenario heading and usage partial-report wording in `task-conversations`, align administrator-only Agent definition creation/editing wording in `agent-configuration` and `workspace-branding`, and update the `Purpose` headers in `postgresql-storage` and `web-search` to reflect retired `sqlite_import.py` and `current_time` clock lookups.
- Refresh top-level repository documentation and workspace hygiene:
  - Update `AGENTS.md` to reference active repository guides (`README.md`, `openspec/specs/`, `docs/DATABASE.md`, `docs/KUBERNETES.md`, and `GUIDELINE.md`) instead of deleted `PRD.md` and `ARCHITECTURE.md`, and cite the gitignored local `DISCUSSIONS.md` path in inline code (`DISCUSSIONS.md`) rather than a tracked relative hyperlink so clean checkouts without a local log have zero broken links while retaining the discussion-log and privacy rules.
  - Remove stale per-Agent Watchdog and `plugin_admin` skill-publishing wording in `README.md`, and update `docs/KUBERNETES.md` both to remove retired `import` / `interrupted-import` QA check prose and to clarify that application CLI/hooks (`init --bootstrap`) only resume incomplete `bootstrap` setups while admitting already-`ready` historical `origin='import'` schemas and leaving any incomplete `import` recovery strictly offline.
  - Remove obsolete `openspec/PRIORITIES.md` (`2026-12-09`) and the 10 completed historical root-level review handoff `.md` files from both the working tree and Git index (`git rm`), and configure root-anchored `.gitignore` rules targeting actual active/default spec handoff names (`/consolidate-current-specs.md`, `/add-sandbox-workspaces.md`) and known review-handoff suffixes (`/*.code.md`, `/*.code.*.md`, `/*.spec.md`, `/*.spec.*.md`, `/*.implementation-review.md`, alongside `DISCUSSIONS.md`) so review handoffs stay untracked without hiding current or future legitimate root documentation (`README.md`, `AGENTS.md`, `CLAUDE.md`, `GUIDELINE.md`, `CONTRIBUTING.md`), subdirectory `.md` files, untracked `docs/SANDBOX.md`, or `openspec/changes/archive/*`.

## Capabilities

### New Capabilities

<!-- None: documentation and specification baseline alignment only. -->

### Modified Capabilities

- `task-conversations`: Align Watchdog child early-return, usage indicator, PostgreSQL queue contention, per-turn vs parked-peer-wait model resolution, rubric grading, budget notice, and thread rename scenarios with `general-purpose` subagents, `mention_agent` peers, and PostgreSQL storage.
- `http-mcp-connections`: Align Worker consent takeover and parent-thread synthesis scenarios with pinned Agent version tool grants and `general-purpose` subagent delegation while preserving historical delegated thread viewing.
- `agent-context`: Rename the catalog-separation scenario heading under `Discover authorized tools and procedures` to refer to the built-in helper rather than a specialist.
- `agent-configuration`: Align reasoning/API-compatibility and run-limit/fallback configuration scenarios with administrator-only Agent creation and updates (`403` for ordinary members; read-only visibility on `GET /api/agents`).
- `workspace-branding`: Align `Save Agent model selections across editor revisions` with administrator-only Agent definition editing.

## Impact

- **Specifications & docs**: Updates `openspec/specs/{task-conversations,http-mcp-connections,agent-context,agent-configuration,workspace-branding,postgresql-storage,web-search}/spec.md`, `AGENTS.md`, `README.md`, `docs/KUBERNETES.md`, and `.gitignore`; removes `openspec/PRIORITIES.md` and the 10 historical tracked root review handoff `.md` files from Git tracking.
- **Runtime code & schemas**: Zero changes to `src/`, `tests/`, `deploy/`, `pyproject.toml`, or PostgreSQL schema generation (`GENERATION = 1`).

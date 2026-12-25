# Super Agent development guide

## Scope and specifications

Use [README.md](README.md) and `openspec/specs/` for product scope, [docs/DATABASE.md](docs/DATABASE.md) and [docs/KUBERNETES.md](docs/KUBERNETES.md) for storage and deployment boundaries, and [GUIDELINE.md](GUIDELINE.md) for collaboration and review.

Keep a dated project discussion log (`DISCUSSIONS.md`) for voice and text conversations. Record the user's question or request, the answer or decision, what actually happened, and any open work. Append later corrections and outcomes so a returning reader can follow the sequence. Link the relevant change, test or commit when available. Keep credentials and private conversation payloads out of the repository.

Use `explore → new → ff → apply → verify → archive` for OpenSpec changes in this project. Run `openspec list` to find an existing change and resume at its current step.

Write all OpenSpec artifacts in English, including main specs, active and archived change documents, casebooks, metadata descriptions and verification reports. Use English for headings, examples, sample messages and place names (such as Shanghai and Singapore). For a localization test, describe the language, input and expected localized behavior in English. Reuse the exact English requirement and scenario titles wherever a delta refers to the same requirement or scenario in the main spec. Preserve identifiers, historical inputs' meaning, observed outcomes and references when translating.

1. **Explore** the problem, intended behavior and acceptance criteria with the user.
2. **New** creates a named change once its scope is clear.
3. **FF** (fast-forward) prepares the proposal, delta specs, design, task list and [manual end-to-end cases](#manual-end-to-end-cases). Use the accepted specs in `openspec/specs/` as the baseline.
4. **Apply** implements the tasks listed in `openspec/changes/<change>/tasks.md`. Check off each task after its verification passes. Ask when a conflict would change user-visible behavior or acceptance criteria.
5. **Verify** checks the implementation against the planned scenarios and publishes the casebook after a pass. If a fix is needed, return to apply and verify the fix.
6. **Archive** the verified change and confirm that its delta specs are reflected in the main specs.

## Project boundaries

- `src/agentos/` contains the FastAPI service, PostgreSQL store (`docs/DATABASE.md`), and independent stateless Python Worker. The live workspace UI is in `src/agentos/static/`. The earlier browser simulation lives in `prototype/` and has its own data and build.
- Configured agents share the Python runtime. Put differences in instructions, model selection and enabled tools. The Worker enforces the tool list of the agent version bound to the thread.
- A thread can span several runs. Persist the question before releasing a Worker that needs user input. A reply resumes the same thread. Keep messages, tool evidence and reported token usage attributable to their task and run.
- Derive the acting user and workspace from the authenticated session. Keep provider credentials on the server and out of logs, browser assets and test fixtures.
- The live UI defaults to English and supports Simplified Chinese. Localize interface text and status labels. Preserve user-authored content, the current thread and the unsent draft when switching languages.

## Python and dependencies

- Use Python 3.12+, four-space indentation, PEP 8 and type annotations compatible with strict mypy. Keep dependencies in [pyproject.toml](pyproject.toml) and update `uv.lock` with uv.
- Do not reinvent the wheel. Reuse Python standard-library modules, native primitives from locked dependencies in [pyproject.toml](pyproject.toml) (such as FastAPI, LangChain/LangGraph, DeepAgents, MCP SDK, psycopg, pytest and Playwright), and existing helpers in `src/agentos/` instead of building custom wrappers, bespoke protocols, hand-rolled parsers or parallel abstractions. Restrict custom infrastructure to project-specific invariants (such as lease fencing, security boundaries and workspace isolation), and propose a vetted dependency rather than re-implementing commodity functionality.
- Use `asyncio` and the existing `httpx.AsyncClient` for model and tool calls. Keep blocking PostgreSQL `psycopg` pool work off the event loop and transactions short. Release the transaction before awaiting a provider, follow the canonical lock hierarchy in [docs/DATABASE.md](docs/DATABASE.md), and use `FOR UPDATE SKIP LOCKED` for multi-Worker queue claiming.

## Tests and verification

### Manual end-to-end cases

1. Whenever you generate or revise `openspec/changes/<change-name>/tasks.md`, write the complete manual casebook beside it as `testcases.md` in the same step. Link the casebook from the task list and reference the relevant case IDs. One case may cover several tasks in the same user journey. During apply, keep this change-local original current. For an older active change with an existing published guide, use that guide as the starting point.
2. Write each case for someone testing the running product. Include a stable case ID, the spec scenario, prerequisites and roles, concrete inputs, detailed numbered actions, observable expected results and evidence to record. Cover specified failure, recovery and access scenarios. Explain how to reproduce controlled conditions in an isolated workspace. Use repository-root paths in code spans for shared setup and file references so the same text works in both locations and after archive.
3. During verify, check the cases against the current UI and commands. Record which cases ran, their outcomes and any unexecuted steps in the verification report. After verify passes, copy the **entire** change-local `testcases.md` to `testcases/<change-name>.md`, confirm the files are identical and link the copy under its product domain in the [manual acceptance index](testcases/README.md). Top-level `testcases/` is a living domain-organized catalog: when a new change supersedes or retires behavior covered by an older guide in `testcases/`, refresh or remove that older top-level copy while leaving archived originals under `openspec/changes/archive/` untouched. If verify requires fixes, update the change-local original and republish after a successful re-verification. The change-local original travels with the change at archive.

### Automated checks

For new behavior or a bug fix, write a failing test, confirm it fails for the intended reason, implement the smallest passing change, then refactor. Use pytest and pytest-asyncio. Keep each test's mutable workspace in an isolated disposable schema inside PostgreSQL `agentos_test` (`AGENTOS_TEST_DB_URL`), keeping `agentos_dev` and `agentos_uat` untouched. Use controlled model responses and HTTP transports for deterministic tests. Retain the 80% coverage target for core business logic.

Run the following from the project root for implementation changes (or use `uv run python scripts/qa.py affected` / `smoke` / `full` to run parallel domain-classified regression + browser E2E smoke and emit the visual HTML dashboard at `dist/test-reports/latest/index.html`):

```sh
uv sync --locked
uv run ruff check src/ tests/ scripts/
uv run mypy --strict src/
uv run pytest tests/ --cov=src/agentos --cov-report=term-missing
uv build
```

For live acceptance, follow [README.md](README.md) to start the API and Worker against the same fresh test database, then run `uv run python tests/acceptance.py http://127.0.0.1:5184`. Verify the real model and tool receipts when reporting a live pass. If an external dependency prevents that check, report what was verified separately. For documentation-only edits, verify the affected references and command syntax.

## Commits

Use `<type>(<scope>): <subject>` with an imperative subject of at most 72 characters. Types are `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `perf` and `ci`. Use the `BREAKING CHANGE:` footer when applicable. Follow [.gitignore](.gitignore) for local secrets, workspace databases, caches and build outputs.

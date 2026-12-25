# Spec Delta

## MODIFIED Requirements

### Requirement: Inspect working context and the local clock

Automatic `context_info` (when any capability group is active) and `conversation`-grouped `current_time` SHALL return a bounded scope view and a UTC or IANA timestamp. `context_info` reports the active Agent, visible virtual roots (`/shared/`, `/memory/` when file reads are permitted, and `{generated_root}/` scopes), memory scope/embedding status, chat and image models, helper availability, active peer `@handle`s, and remaining limits without secrets.

#### Scenario: Check context before delegating

- **WHEN** the Agent checks its context after one model turn and before `general-purpose` delegation
- **THEN** it sees the current model, built-in helper availability, remaining calls, time and token estimates labeled as estimates. The `general-purpose` child sees its child scope without `task` or `mention_agent`. Inspection changes no model or grant.

#### Scenario: Check time without a network connection

- **WHEN** an Agent with `conversation` enabled and `web` disabled requests UTC, `Asia/Shanghai` and `Invalid/Zone` via `current_time`
- **THEN** the first two results contain the zone and offset at the current instant, the third reports an invalid zone, and no HTTP lookup occurs.

#### Scenario: Inspect thread Agent roster, /shared/ root, and remaining hop allowance

- **WHEN** `@architect` executes at `hop_index = 1` (`max_hops = 3`) in a thread shared with active `@security-reviewer` and removed `@perf-reviewer` and invokes `context_info`
- **THEN** the result lists `/shared/` among visible virtual roots, discloses active peer `@security-reviewer` (excluding removed `@perf-reviewer` from active handoff targets and omitting peer private tools or secrets), and reports `hop_index = 1`, `max_hops = 3`, and `remaining_hops = 2`.

#### Scenario: Inspect bound image model, generated root, and remaining image call budget

- **WHEN** an image-enabled Agent configured with `max_image_calls=6` completes one `generate_image` call first in a single-Agent thread (including a legacy collision-prefixed task) and then as `@visual-designer` in a multi-Agent thread (delegating to `general-purpose`) and invokes `context_info`
- **THEN** `context_info` reports the bound image model name, `visual_check_available` reflecting the primary chat connection's `"image"` setting, the resolved `{generated_root}/main/` active write root in single-Agent runs or `{generated_root}/main-<agent_id>/` in multi-Agent runs (shared by parent and `general-purpose`), and `remaining_image_calls = 5` without exposing base URLs or API keys.

#### Scenario: Report mounted memory virtual root and active embedding mode without secrets

- **WHEN** an Agent with `files_read` enabled invokes `context_info` first in a single-member private thread and then in a multi-member shared thread
- **THEN** `context_info` lists `/memory/` in `virtual_roots`, reports `user` memory active in the private thread and withheld in the shared thread alongside `agent` and `workspace` scopes and the active semantic/lexical retrieval mode, and exposes zero provider URLs or API keys.

### Requirement: Recover the plan and published history

`write_todos` SHALL echo the current invocation's updated checklist without `read_todos`, and `conversation`-grouped `search_history` SHALL accept `scope` (`"thread"` default, `"memories"`, `"my_threads"`, or `"all"`). `"thread"` returns `public` excerpts within the Run's `snapshot_msg_seq` in the current thread; `"memories"`, `"my_threads"`, and `"all"` execute hybrid `RRF` retrieval restricted to permitted memory scopes and accessible `public` threads.

#### Scenario: Find an earlier decision after a pause

- **WHEN** the Agent updates a two-item plan via `write_todos`, asks a question, resumes after a restart, updates one item via `write_todos`, and searches history for `violet-92`
- **THEN** `write_todos` returns the preserved checklist items with their latest statuses, `read_todos` is absent from the tool catalog, and `search_history` returns the matching published message with a stable reference while tokens present only in another thread, a draft or a trace yield no hit.

#### Scenario: Search speaker-attributed public messages across participating thread Agents

- **WHEN** member `alice` posts one note containing `amber-41`, `@architect` and `@security-reviewer` each assemble and publish `amber-41` in their replies (without literal `amber-41` in their trigger prompts) while `@architect` writes `amber-41` in private `/scratch.md`, and a parallel peer later publishes `late-peer-88` after a slow peer's `snapshot_msg_seq`
- **THEN** a post-stage `search_history` for `amber-41` returns exactly three `public` excerpts attributed to `alice`, `Architect`, and `Security Reviewer` (omitting `/scratch.md`), while the slow peer's in-stage `search_history` (including paginated cursors) returns zero hits for `late-peer-88` until a subsequent stage or turn.

#### Scenario: Search memories and authorized past threads with hybrid semantic RRF and strict ACL

- **WHEN** `alice` has an earlier private thread discussing `198.18.0.107` and `google_doh` plus a personal `/memory/user/preferences.md` entry, `bob` has a separate private thread containing `bob-secret-77` that `alice` is not a member of, and an Agent running for `alice` invokes `search_history` first with default `scope="thread"` and then with `scope="my_threads"`, `scope="memories"`, and `scope="all"` using a conceptual paraphrase
- **THEN** default `scope="thread"` searches only the current thread, while `scope="my_threads"`, `scope="memories"`, and `scope="all"` return `alice`'s matching earlier thread (`thread_id`, `thread_title`, `message_seq`, `score`) and authorized memory excerpts via hybrid `RRF` ranking and return zero hits from `bob`'s private thread (or from `alice`'s `/memory/user/` when `alice`'s Run is inside a multi-member shared thread).

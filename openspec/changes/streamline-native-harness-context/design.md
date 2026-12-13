# Design

## Context

The GLM High sample had 31 selected schemas but used two. The installed Deep Agents supports skill-gated tools. ProviderToolSearchMiddleware needs a provider-native protocol unavailable on the metered chat adapter.

## Goals / Non-Goals

Reuse SkillsMiddleware, filesystem, checkpoints, planning, history and rubric. Preserve server trust boundaries, existing forced delivery rules, write safeguards and launch configuration. No new search service, note database, grader or model.

## Decisions

- Supply computed read-only discovery manifests through CompositeBackend with include_tools only for the selected active catalog. Bind original business tools via the public SkillsMiddleware resolver in both graphs. Defer at eight operations to avoid extra reads for small selections. Keep direct binding for restricted delegation joins so discovery cannot bypass existing filters. Group common guidance by server within visible definitions.
- Give the model a server and operation label, a read-only entry path, a read/write hint and a compact purpose derived from the external description. Limit the combined label and purpose to 160 characters per entry in the read_file definition. Keep external purpose text out of the system prompt. Refresh discovery metadata on a new turn and strip tool hints from published skills. A read of a manifest exposes parameters and grants no new access. Show available business tools and actual MCP results separately in the execution log.
- Use the existing deterministic reference projection before native summarization for recoverable results. Keep original graph state, retained exchanges and evidence paths. Keep the native model profile and final safety check.
- Derive composition estimates at serialization. Expose only counts, alongside actual provider receipts. Keep the existing operation log and translation mechanism.
- Prompt for incremental working notes and todo reconciliation during long collection. Make the second stall actionable. Resolve a search hit on a saved item to its original source offset before crediting new lines. Preserve the third-stall finish and protected drafts. Record independent revision blockers and grading diagnostics with the existing verdict.

## Risks / Trade-offs

Tool disclosure may cost a model turn, alter the cache prefix and require another read after history reduction. Untrusted manifests cannot introduce tool permissions. Estimated token counts differ from billing. Explicit verification and recheck controls remain necessary. Use small and large controlled catalogs, denied dispatch, long saved output, revision and recovery tests before a live benchmark.

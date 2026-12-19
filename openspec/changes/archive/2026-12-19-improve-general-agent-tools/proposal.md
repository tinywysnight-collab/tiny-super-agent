# Proposal

## Why

The General Agent can search for sources and edit virtual files, but members cannot yet take a task from a linked page or an attachment to a downloadable report. Agents also need a reliable way to discover authorized tools and data, manage long tasks and keep members informed.

## What Changes

- **BREAKING** New Agents and a fresh General Agent start with every system tool checked, including Web search. Administrators can clear any or all. MCP operations, per-server resources and wheels start unchecked. Restore saved choices on edit and preserve the exact tool sets of pre-upgrade versions and threads.
- Document who implements each tool and what AgentOS adds. In both editable and read-only views, show the source, selection and a visible description of what each tool does, where it acts and any important limits. Support English and Simplified Chinese.
- Read a public page as bounded text with source evidence. Keep searches, weather and local time independent of page retrieval.
- Let members attach images, PDFs and text data to a message. Reuse read-only file access and send media only to a compatible model. Apply a multi-file patch atomically and deliver downloadable files to the thread.
- Support local time, scoped tool and skill discovery, context and plan inspection, manual compaction, current-thread search, progress messages, brief waits and thread renaming. Keep existing clarification and delegation semantics.
- List and read authorized MCP resources. Accept generated or edited images from selected MCP tools as thread files. Retain provider-specific behavior behind existing grants.
- Keep results, failures and recovery attributable to the correct call without exposing raw payloads in diagnostics.

## Capabilities

### New Capabilities

- `thread-files` covers message attachments, controlled media reads and atomic patching of thread files.
- `agent-context` covers discovery, time, planning, history and context management within the executing scope.

### Modified Capabilities

- `agent-configuration` defines tool ownership, visible explanations, defaults, deselection and version isolation.
- `workspace-skills` preserves pinned releases when the administrator disables file reads.
- `web-search` adds separately authorized public page retrieval.
- `model-connections` records image and PDF input support per connection revision and enforces target compatibility across primary and fallback dispatches.
- `task-conversations` covers progress, brief waits, renaming, call evidence and recovery.
- `http-mcp-connections` adds endpoint-bound server resource grants, validated image results and direct tool binding when file reads are off.
- `interface-localization` covers tool settings, attachments and system feedback in both interface languages.

## Impact

Extend the existing Agent and model editors, Router and thread composers, FastAPI validation, PostgreSQL storage, Worker graph, MCP adapter and diagnostics. Supply controlled fixtures and end-to-end cases. Reserve sandboxed Shell and Python for a separate change. The coverage table in [the design](design.md) maps the reference catalogs and explains which complex capabilities require independent work.

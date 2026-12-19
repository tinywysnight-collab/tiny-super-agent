# Proposal

## Why

Members can upload an image or PDF and only learn after submission that the selected connection cannot read it. Administrators need explicit control over original files and locally extracted PDF text, and members need clear errors and a shorter list of tools on Agent screens.

## What Changes

- Default image and PDF uploads to disabled for new or unconfigured model connections. In Model connections, administrators use one switch for PNG and JPEG and a separate PDF control with three options, Disabled, Extract text only and Send original PDF. Preserve saved choices until edited.
- **BREAKING** Reject unsupported image and PDF submissions before accepting the message. Show a file-specific error when the member selects a file, preserve the draft and recheck the full set on send. Automatic routing considers only Agents that can handle every attachment. An explicit target never changes silently.
- Use the connection's chosen representation on an authorized `read_file`. Report provider format rejection to the member even if a single text recovery succeeds. Disabled PDF input never triggers local extraction.
- Return bounded text with page numbers and a continuation offset. Identify pages with no usable text or failed extraction, including partial reads. In local text mode, scans without usable text require a searchable copy or a transcription.
- Display 17 system tools with descriptions on Agent creation, editing and details. Hide tool discovery, context information, both planning tools, conversation compaction and short waits on those screens. Retain all six in the runtime catalog and diagnostic records.
- Keep visible system defaults checked and external grants unchecked on creation. Preserve hidden grants when editing a subset and retain a way to explicitly disable all system tools.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `thread-files` checks attachment eligibility at selection, routing and submission, and provides authorized, bounded PDF text reads.
- `model-connections` defines opt-in image and PDF modes and checks the actual target on every attempt.
- `agent-configuration` separates UI visibility from versioned grants and defines how partial edits and explicit clearing work.
- `interface-localization` explains the displayed tools, attachment errors, PDF delivery choices and extraction limits in English and Simplified Chinese.

## Impact

The Worker attachment backend, graph middleware and model adapter reuse the existing `pypdf` dependency. The catalog, Agent save API, store and live workspace UI gain an explicit distinction between visible selections and full grants. The upload API, message transaction and Router enforce the media policy. Clients must handle rejected selections and the new `pdf_text` mode. Preserve historical versions, attachment limits and access to original downloads. Update the tool inventory, model help, automated checks and manual acceptance coverage. No database migration, OCR model, external parsing service, new model tool or execution permission is planned.

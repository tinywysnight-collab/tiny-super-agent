# Spec Delta

## ADDED Requirements

### Requirement: Enforce streaming archive decompression and plugin output byte caps

When validating uploaded Python wheel metadata or Skill ZIP archives, the platform SHALL enforce decompressed per-entry and cumulative byte caps by streaming bounded chunks rather than trusting ZIP header sizes, and Workers SHALL cap plugin subprocess standard-output bytes so runaway output terminates the subprocess immediately without exhausting Worker memory.

#### Scenario: Reject forged ZIP headers and oversized plugin subprocess stdout

- **WHEN** an upload supplies a ZIP entry whose declared `file_size` header is small while its compressed stream expands past the permitted byte cap, or an executed wheel tool writes more than 4 MiB to standard output
- **THEN** archive inspection aborts at the byte cap with HTTP 422 without buffering the full decompressed payload, and the Worker terminates the runaway plugin subprocess and returns a bounded tool error without crashing the Worker process.

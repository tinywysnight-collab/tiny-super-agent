# Spec Delta

## MODIFIED Requirements

### Requirement: Deliver immutable files inside the current thread

An authorized main Agent SHALL use `export_file(path)` to deliver an immutable snapshot of a supported virtual text file (`<= 5 MiB`, from private root or `/shared/`) or a verifiably caller-produced (`runs.agent_id`) validated generated PNG/JPEG image (`<= 15 MiB`, across `{generated_root}/main/` and `{generated_root}/main-<agent_id>/`, while uploads stay `<= 5 MiB`). Only `role='export'` PNG and JPEG snapshots SHALL support authenticated inline preview alongside download.

#### Scenario: Turn a data attachment into a downloadable report

- **WHEN** a member attaches a CSV containing `A,7` and `B,11`, asks for a Markdown total, then asks the Agent to edit the working copy
- **THEN** the Agent can read the text via `read_file`, deliver a report containing 18 and change its working file. The original download still contains 18 after refresh, while an unauthorized member cannot retrieve it.

#### Scenario: Deny a protected export and retry with a working file

- **WHEN** an Agent tries to export a skill, raw receipt, another scope's file or a remote URL and then exports its own valid text report
- **THEN** only the valid snapshot appears in the thread, with a safe display name and download disposition. No public link or external upload is created.

#### Scenario: Export a collaborative /shared/ report after peer edits

- **WHEN** `@architect` writes `/shared/summary.md`, `@security-reviewer` updates `/shared/summary.md` via `apply_patch`, and `@architect` calls `export_file("/shared/summary.md")` before editing `/shared/summary.md` again
- **THEN** the exported thread download captures the exact post-review bytes at export time, later mutations to `/shared/summary.md` leave the downloaded artifact unchanged, and each file mutation and export records attributable receipts under its executing Agent's run.

#### Scenario: Export a high-resolution generated image up to 15 MiB while keeping uploads at 5 MiB

- **WHEN** a member tests `POST /api/uploads` at exact `5 MiB` (`5,242,880` bytes) and `5 MiB + 1 B` (`5,242,881` bytes), and an image-enabled Agent generates and exports both an `8 MiB` lossless `2K` PNG and an exact `15 MiB` (`15,728,640`-byte) PNG while also exercising `15 MiB + 1 B` (`15,728,641` bytes), pixel-limit excess, and `>5 MiB` text export attempts
- **THEN** the `5 MiB` upload succeeds while `5 MiB + 1 B` and `>5 MiB` text exports fail (`413 upload_too_large` / `export_too_large`), both the `8 MiB` and `15 MiB` generated PNGs persist in `thread_files(role='generated')` and publish byte-identical `role='export'` snapshots through `apply_patch_tool.py` and `thread_files.py`, and `15 MiB + 1 B` or pixel-exceeded upstream payloads fail safely without partial rows.

#### Scenario: Preview and download an exported thread image safely

- **WHEN** a thread contains a raw uploaded PNG (`role='upload'`), an unexported generated PNG (`role='generated'`), an exported PNG (`role='export'`), and an exported Markdown/PDF file, and an authorized participant, a member whose thread access was revoked, an uninvited workspace colleague, and a foreign-workspace user request `?disposition=inline` and default download URLs
- **THEN** only the `role='export'` PNG (and JPEG) returns `Content-Disposition: inline` (with `Content-Security-Policy` sandbox headers, `X-Content-Type-Options: nosniff`, and `Cache-Control: private, no-store`), renders an inline thumbnail with click-to-zoom preview, and downloads exact bytes; the raw `role='upload'` PNG and non-image exports enforce `Content-Disposition: attachment` even with `?disposition=inline`; the unexported `role='generated'` ID returns HTTP 404; and uninvited, revoked, or foreign-workspace users receive HTTP 404 on every endpoint.

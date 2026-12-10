## Context

The API and Worker share durable SQLite storage. Skills consist of instructions and reference material. Every thread already binds its Agent execution version.

## Goals

Support administrator preview and publication, author selection and selective Worker reads in English and Simplified Chinese.

## Decisions

- Normalize the ZIP in memory and validate its paths, sizes, UTF-8 text and YAML front matter. The archive may have one wrapping folder. Keep the accepted documents in SQLite and hash their normalized contents for idempotent publication.
- Bind the preview to the submitted content. The publish action verifies the digest again. Associate immutable releases with the existing Agent version through a separate table.
- Advertise names and descriptions in the Agent instructions. Offer a read-only framework tool for the selected skill and filename. It reads the release associated with the executing Agent version. Worker replacement and workspace delegation use the same lookup.
- Use the existing plugin administrator role. Members can inspect published metadata and choose releases. Render user-supplied text as escaped content.

## Risks and scope

Limit a ZIP and its expanded text to 2 MiB and 64 entries. Accept Markdown and plain-text references. Uploaded procedures cannot install dependencies or grant additional provider permissions.

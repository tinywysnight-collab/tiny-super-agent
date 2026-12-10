## Context

The Agent already stores a model string and tasks store an effective model. The Worker constructs a chat client from one deployment URL and credential. Both Router decisions and Agent turns currently use that client. A thread also binds a specific Agent version and can survive clarification, delegation and Worker replacement.

## Goals

Support simultaneous endpoints, switch models on the next member turn and make each actual provider call traceable. The first release covers OpenAI-compatible endpoints and model selection through the Agent editor.

## Decisions

1. Store workspace-scoped, stable connection IDs, display names, endpoints, model identifiers and secret references. Reuse the existing administrator identity and server-side credential protection. The editor offers a named connection or an explicit inherit-default choice. The API never returns an existing secret. Provide English and Simplified Chinese labels.
2. Bind the model when the transaction accepts a new member message for a known Agent. Duplicate deliveries reuse the same turn. For automatic routing, bind the Router connection when the request is accepted and bind the Agent connection when assignment is persisted. Bind child turns at dispatch. A resumed internal continuation of the same turn, including parent synthesis or Worker recovery, uses its original binding. A member answer to a pending clarification starts a new turn.
3. Persist enough information to reproduce the endpoint and model of an accepted turn after later edits. Store a protected credential reference, outside conversation history. Build the provider client from the recorded selection at each execution entry point. Continue using the thread-bound version for instructions, skills, delegate choices and tools. GitHub approvals and member identities follow their existing rules.
4. Attribute calls and receipts to the turn and its recorded connection, preserving the provider-reported model where available. Keep prior accounting intact when a selection or connection label changes.
5. Bootstrap existing workspaces from deployment settings, including legacy explicit model identifiers on that endpoint. Support current Worker-side credential sources without requiring the API to read a Worker-only key. Backfill queued or active legacy work from its persisted effective model. Keep historical receipts as recorded.

## Provider API key storage

Use the existing server-side Fernet helper backed by `cryptography.fernet.Fernet`. Fernet uses AES-128-CBC with a fresh random IV for encryption and HMAC-SHA256 for authentication. Its 32-byte key is URL-safe Base64 encoded in `AGENTOS_CREDENTIAL_KEY`. Provision the same stable value separately to the API and all Workers, including replacements. [Fernet implementation](https://cryptography.io/en/latest/fernet/#implementation)

Encrypt newly submitted and replacement provider keys before passing them to SQLite. Persist only the resulting token in the credential record. A turn stores a credential reference. The provider client decrypts the credential in server memory when authenticating a provider call. A read or save response exposes only the configured status of the secret. Keep both key values out of diagnostics and usage records. Legacy deployment-supplied credentials continue to use their existing sources.

## Risks and trade-offs

A model switch sends the thread context required for the next turn to the selected provider. The Agent editor should identify the connection and model clearly. Providers can differ in context capacity and tool support. Report a provider failure against the selected connection using existing execution diagnostics.

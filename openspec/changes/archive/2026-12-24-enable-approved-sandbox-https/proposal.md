# Proposal

## Why

The development network resolves public web destinations to synthetic addresses. Sandbox administration also offers an HTTPS option without a configured proxy. This makes a rejected profile look like a broken sandbox installation. After restoring network access, the page fetcher still rejects valid public forecast JSON and the floating project card obstructs the conversation.

## What Changes

- Show whether approved HTTPS is configured. Disable its selection with a localized explanation when missing and keep server-side checks authoritative.
- Provide an opt-in GitHub-only Squid CONNECT service in the sandbox support chart with a separate ClusterIP, restricted ingress and destination pinning. Preserve package-only access and the existing external proxy option.
- Select the existing encrypted resolver explicitly on the local development Workers. Exercise real Beijing weather and positive and negative network controls on gVisor.
- Read UTF-8 application/json through the existing web_fetch grant with the usual transport and diagnostic limits. Verify extended Beijing weather through a real Agent.
- Put Sandbox projects in a collapsed section of the thread sidebar. Keep controls accessible on desktop and phones without granting, disabling or deleting anything when the section is toggled.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `agent-configuration` — Explain unavailable HTTPS before an administrator attempts to enable it.
- `kubernetes-deployment` — Offer a separately authorized, managed GitHub proxy in the local sandbox support release.
- `web-search` — Allow bounded public JSON as untrusted text with source metadata.
- `task-conversations` — Keep project controls in a dedicated, independently collapsible conversation panel.

## Impact

The profile discovery API, localized controls, sandbox support chart, web fetcher, conversation layout, tests and deployment instructions change. Only the local dev release opts in. No schema changes, changes to existing grants, automatic external DNS opt-in or global network exceptions.

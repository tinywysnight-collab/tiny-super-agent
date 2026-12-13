# Manual acceptance for renewable evidence and tool correction

## Setup

Start an isolated native API and Worker with a fresh SQLite database as described in `README.md`. Use an owner account, a second member and a controlled model and MCP service. Use `tests/test_native_continuity.py` as the scripted provider and authorization fixture. Run `uv run pytest -q tests/test_native_continuity.py tests/test_verification_retry.py tests/test_mcp_connections.py` from the repository root. Record counts, status codes and public event fields only.

## CT-01 Access expires during an assessment

**Prerequisites and roles** Owner, renewable personal OAuth and a read-only lookup operation.

1. Ask "Check the East total." Add a separate line `/verify Confirm the source.` Have the fixture return seven and the model return a grounded draft.
2. Expire the access token during grading. Return a fresh grant from the same issuer, client, member and resource. Repeat at a later evaluation boundary.
3. Inspect the result, refresh count, model calls, receipt revision and session established on a subsequent read.

**Expected results and evidence** The original evidence remains usable and the decision is not replayed. The next remote read uses a fresh session. Record the unchanged authority and count of evaluations.

## CT-02 Renewal cannot establish continuity

**Prerequisites and roles** Owner and second member with separate credentials.

1. Repeat CT-01 with a rejected exchange, a scope change and a disconnected grant in separate tasks.
2. During a refresh, replace the original account or have a second refresh complete first. Inspect the resulting credential identity through fixture assertions.
3. Attempt to use the original evidence as the second member.

**Expected results and evidence** Changed or expired unrenewable authority blocks delivery. Newer credentials survive stale responses. No member gains another member's access. Record rejection and session counts.

## CT-03 Replace a rejected proposal

**Prerequisites and roles** Owner, scripted native Agent and read-only fixture.

1. Ask "Look up the East total." Have the provider propose one valid read alongside an unavailable tool. Repeat with invalid JSON arguments.
2. Inspect the next model request. Have it select a valid alternative and then answer.
3. Inspect the execution log and provider usage. Repeat with a child context.

**Expected results and evidence** The first batch never executes. The new decision receives a concise position and cause at the tail. Only accepted tools have receipts. Record both model request IDs, usage, available tools and final status.

## CT-04 Preserve hard stops

**Prerequisites and roles** Owner with one disposable task per variant.

1. Return two successive unavailable proposals. Then test a duplicate ID and a missing ID on fresh tasks.
2. Set the turn limit to one and reject its only proposal. Trigger tool-free finalization separately.
3. Inspect the dispatch ledger for a denied action or uncertain write and check the affected task in the UI.

**Expected results and evidence** No third corrective decision, unauthorized action or replay of pending effects occurs. Existing summary and error rules remain. Record model costs and dispatch counts.

## CT-05 Resume only an identical assessment and stop when identity cannot be established

**Prerequisites and roles** Initiating owner and unrelated member. Use the isolated database and checkpoint fixture in `tests/test_native_continuity.py`.

1. Repeat CT-01 with expiry at initial grading and unavailable renewal until the task fails with source_unavailable. Preserve the private LangGraph checkpoint and initial checking receipt.
2. Enable the same grant renewal and request recovery for that task and failed run as the owner via the fixture. Inspect the new run and its first provider request.
3. Repeat with a different member, altered draft or criterion, missing checkpoint, missing checking receipt and a second recovery request.

**Expected results and evidence** Only the exact owner-authorized match queues one linked assessment. Record original and new run IDs, model, remaining budget and zero new collection calls. Each invalid case leaves the source unchanged and adds no run.

## Deployment

After the checks restart the five idle Workers. Confirm fresh heartbeats. Inspect the last requested failed grading attempt as its initiating member. If recovery is eligible, verify the same task, original source set and remaining budget, and confirm no collection or remote tools are replayed. Record the outcome or the precise blocker.

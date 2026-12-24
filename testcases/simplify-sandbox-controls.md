# Sandbox controls and Worker web access

## Setup and evidence

Use a new trial for each case unless a step explicitly continues one. Use only synthetic files, public samples and test identities. For every case record the build, date, case ID, role, locale, expected and actual results, relevant redacted event or request IDs, and steps that could not run. Never capture credentials, headers, prompts from private threads, real DNS answers or raw provider bodies. Keep the fixture's private directory out of the repository.

### Controlled application for SC-01 through SC-11

1. From the repository root use a local PostgreSQL test database. Start `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_sandbox.py serve --seed-foreign`. Confirm the disposable schema and loopback URL. Run `--check-browser` as an additional flag in a separate fresh invocation for the automated browser pass.
2. Open the printed URL in separate browser profiles. Use the temporary password file under the printed controls directory for owner (administrator and thread owner), member (invited to Fixture project), outsider and foreign (other workspace). Use the printed Agent, task, project and foreign IDs. Developer, Tester and Reviewer have General access. Coordinator starts without it. Wait for seeded runs to finish and record baseline counters. Verify Developer already has all five groups. The single `web` group supplies both Web tools. Keep `conversation` for `current_time`. For SC-01 the fixture sets `AGENTOS_SANDBOX_HTTPS_PROXY=http://proxy.invalid:3128` before seeding, only in its controlled process. Assert zero real proxy traffic.
3. Put an array in `next.json` in the controls directory before each scripted message. Use `[]` for a plain reply and `[["execute",{"command":"true"}]]` for one controlled command. Use `status.json` for creations, calls, stops and operation identities. Create an empty named barrier file to pause at that stage and remove only that file to resume. The controlled provider simulates commands. Verify real processes and files in SC-14.
4. For API checks, inspect the signed-in browser's requests and resend a local synthetic request in the indicated session, with its own workspace request header. Use `GET /api/tasks/{task_id}/sandboxes` for inventory and the corresponding POST for actions. Copy a current payload, replace only specified fields and use a fresh request ID unless testing replay. Record status codes and safe field differences.
5. The following test-only inputs are deliverables of tasks 3.1 and 5.1. Use them only with this loopback harness after implementation. Start a fresh fixture with the specified `--history` variant when requested. Write the specified `scenario.json` object in its controls directory before the next message. Require acknowledgement in fixture status, including sanitized contact counts, revisions and phase ordering. Model and DNS faults use simulated transports. No synthetic destination is contacted. Missing fixture support counts as an unexecuted step.
6. After each case release barriers, stop the fixture and confirm disposal of its temporary schema and files. Never alter the laptop tunnel, system clocks, real PVCs or other deployments to reproduce a fault.

### Live trial for SC-12 through SC-14

Use a dedicated operator and an isolated minikube test release following `docs/KUBERNETES.md`, `deploy/sandbox/README.md` and the setup in `testcases/add-sandbox-workspaces.md`. Reserve unique trial identifiers, namespaces, Secrets, volumes and a disposable schema in `agentos_test`. Keep dev and acceptance deployments untouched. Use only an approved test model and synthetic requests. Record per-Worker mode, test role and rollout status without dumping environment or Secrets. Remove only the trial after retaining evidence. Separately follow `README.md` to start the real API and Worker on the same fresh test schema and run `uv run python tests/acceptance.py http://127.0.0.1:5184`. Require actual model and tool receipts for a live pass.

## SC-01 — Grant execution once

**Scenarios** — Enable the available General profile · Save a version without widening existing access · Reject invalid sandbox settings · Preserve a policy choice when profiles change

**Setup and roles** — Owner and member. One enabled General profile. Keep an existing Coordinator thread open.

1. As owner open Coordinator in the Agent editor. Select a Skill, remove file write, inspect the switch and try to enable execution. Restore both file groups. Check the displayed revision, root authority, persistence, sharing and network label. Enable the switch, save and create a new thread.
2. Change only the instructions, inspect the submitted fields and compare both threads. Pause that profile in profile administration, save another unrelated edit and then resume it. Create a second revision with `approved_https` alongside `packages`. Verify successful creation and both labels. Open a fresh Agent and try granting without choosing a revision.
3. As member inspect the control and replay a grant change. As owner submit a nonexistent revision and then a grant without file read. Try a custom tool named `execute`. Finish by explicitly disabling the grant and file groups together.

**Expected** — The switch starts off. Skills never confer access. Missing permissions and unavailable profiles are explained. The editor preserves an untouched pin by omission, requires a policy choice when ambiguous and never broadens access. Member mutation returns 403, invalid grants return 422, the reserved name is refused and no partial save occurs. Removal affects only the new version.

**Evidence** — Before and after version IDs, grant omission, refusal codes, thread pins and localized editor screenshots.

## SC-02 — Send a message without provisioning compute

**Scenario** — Start without configuring storage

**Setup and roles** — Owner, eligible Developer and ungranted Coordinator. Use a blank new thread and the initial provider counts.

1. Select only Developer. Leave defaults in place, set `next.json` to `[]` and send “Reply with ready.” Inspect the composer, row, inventory and operations.
2. Create a second Developer thread with Off selected. Repeat with Coordinator alone, automatic routing and the seeded Channel thread. Invite Developer to an existing unassigned thread.
3. Refresh each thread and compare counts and assignments.

**Expected** — The first composer previews automatic dedicated access with no Apply step. The thread shows exactly one assignment waiting for first use and zero new creations. Opt-out, ineligible, automatic, Channel and invitation paths grant no implicit access.

**Evidence** — Composer and row screenshots, creation request choices, roster IDs and provider count deltas.

## SC-03 — Share explicitly and remove a participant

**Scenarios** — Configure a mixed roster · Choose a shared group deliberately · Change the membership of a live project

**Setup and roles** — Owner, member and outsider. Use Developer, Tester, Reviewer and Coordinator with synthetic source files.

1. Enter “Review sample.txt” and open advanced settings. Group Developer and Tester, keep Reviewer dedicated and Coordinator off. Cancel the sharing warning. Check the draft and effective choices. Repeat and confirm after reading the names and visibility warning.
2. Send the message. Use a controlled write of `sample.txt` in the actual project prefix, read it as Tester and try as Reviewer. Mention Reviewer and inspect its target. Remove Tester during a held operation, release it, re-invite Tester and check version and access before reassigning.
3. On Fixture project replay a change as member and inspect the thread as outsider. Try a second assignment, a foreign ID and a participant with a different pinned profile or Skill revision.

**Expected** — Only the named pair shares one project. Reviewer uses its own project. Cancellation has no side effect. Removal fences later publication and access while preserving files. Re-invitation preserves the original version and requires a new explicit grant of project access. Invalid requests cannot disclose another workspace or create two assignments.

**Evidence** — Participant handles, effective project IDs, read results, rejection codes and fenced operation outcome.

## SC-04 — Repeat a live assignment safely

**Scenario** — Repeat the effective selection

**Setup and roles** — Owner and member in Fixture project. Hold a Developer command with the `hold` file until its operation has a holder. Keep two owner tabs.

1. Send an assign action for Developer with the current revision, dedicated mode and no project ID. Repeat with the same request ID, then a fresh ID and the current project ID.
2. Reuse the first request ID with mode None. Try a new ID with an older revision. As member replay the unchanged choice. Release the barrier and verify completion.
3. Repeat unchanged requests in confirmed shared mode and in None. From two tabs submit different choices against the same revision. Refresh before trying an explicit different project of the same mode.
4. Observe assignment, pause, resume and revocation in both owner tabs without reload. For a private reassignment check no outsider or foreign notification. Submit a fresh matching grant during pause, after revocation and with execution disabled. Repeat None while unassigned.
5. In the two-used fixture race opposite switches between two retained projects using separate sessions and a synchronized start at the same revision. Repeat from the opposite starting project. Check sorted lock traces and no deadlock.

**Expected** — Matching replays return the recorded result. Fresh equivalent choices preserve project count, revisions, holder, generation, fence and process. Conflicting replay and stale edits return 409. Member mutation is denied. One competing change wins, the other is stale and a different ID always undergoes validation. Unavailable nonempty grants return 422 `sandbox_unavailable`. None on an unassigned participant returns 200. Both owner tabs update automatically.

**Evidence** — Redacted request and response pairs, before and after state counters and number of stops.

## SC-05 — Restore the correct history

**Scenarios** — Reuse the same dedicated workspace · Resolve ambiguous or blocked history · Prevent silent replacement of unavailable storage

**Setup and roles** — Owner and foreign user. Start fresh fixture variants with `--history one-used`, `empty-only`, `empty-mixed`, `empty-incompatible`, `two-used`, `seeded`, `mixed` and `blocked` separately. Mixed combines one compatible used project with one missing project. Empty-mixed has an older profile-mismatched empty record and two compatible empty records with equal timestamps and distinct IDs. Empty-incompatible has only unused records with different profiles or Skill releases. Verify generation zero and no meaningful evidence on all empty records. Record `sandbox_controls` counts per task and actor in fixture status. Each seeds an unassigned Developer and dated records. The first includes one project with `keep.txt` and newer empty records. Seeded includes one read-only and one independent seed at generation zero. Blocked includes unavailable storage and an empty record.

1. Enable dedicated access on one-used and read `keep.txt`. Turn it off, wait for stopping to finish and enable it again. In empty-only repeat the operation and compare creation times and IDs.
2. In two-used and seeded inspect History, cancel the chooser, then select the older candidate. Try a foreign project, a different Agent's project and a stale choice after another tab changes assignment.
3. In blocked inspect the reason and attempt restoration. Repeat with `scenario.json` set to `{"history":"busy"}`, then stopping, quarantined, incompatible and input-revoked variants. Try resuming a saved checkpoint after a real assignment change, then send a new message.
4. On mixed and two-used, send dedicated without an ID twice. Compare 409 `sandbox_choice_required` and unchanged journal counts. Inspect the refreshed authorized choices, meaningful flag and revision. Select a reusable project with a fresh request ID and current revision. On blocked expect 409 `sandbox_history_unavailable`. Verify no new assignment, volume or journal entry on either error.
5. In seeded use `{"history":"seed-source-revoked"}` before explicit selection and repeat with `seed-manifest-changed`. Verify 409 `sandbox_invalid_seed` for each dependent seed. With `installed-copy` verify the independent copy can reopen after source revocation.

6. In empty-mixed and empty-incompatible note the inventory and provider counters. Submit dedicated without a project ID. Repeat with a fresh request ID and current revision. Compare all project IDs and counts, inspect History and try explicitly selecting the incompatible empty record.

**Expected** — One used project and its verified files take priority. Empty-only reuses the earliest compatible record without provisioning. Empty-mixed picks the lower compatible ID at the tied timestamp and creates nothing. Empty-incompatible creates exactly one project across both requests. Neither variant returns a history conflict or starts compute or storage. Incompatible empty records remain unchanged in History and explicit selection returns 422 `sandbox_incompatible`. Multiple meaningful candidates need an explicit dated choice. Blocked meaningful history never triggers a silent empty replacement. No cross-scope disclosure or automatic deletion occurs. An invalid old target fails closed and only the new message follows the new assignment.

**Evidence** — Candidate labels, chosen IDs, marker read, counts, denial reasons and original versus new run target.

## SC-06 — View downloads and recover storage

**Scenarios** — Find published files without waking compute · Lose or delete a volume · Distinguish recycling from data deletion

**Setup and roles** — Owner and member in Fixture project. Publish a synthetic `sample.pdf` through `export_file` from the seeded project prefix. Use `write_file` to add an unpublished text marker named `keep.txt` under the same prefix.

1. Recycle from a quiescent state. Open View files as both users and download the PDF. Compare creation counts. Repeat in a thread with no exports. As owner save a selection containing `keep.txt` and wait for a ready revision. Import it read-only into another unused project and copy it independently into a new project in another thread. Try an independent copy in the source thread and repeat the cross-thread request as a user without source access. Both attempts must fail.
2. Create the `missing` flag, request access to the original sleeping project and inspect the recovery message. Clear the flag, restore the fixture's original binding and retry. Confirm no empty volume appeared.
3. Stop the instance. As member look for destructive actions and try a direct delete. As owner cancel deletion once. Set `hold-cleanup`, confirm deletion for the correct project and inspect pending or failed cleanup. Clear the flag, observe cleanup completion in both tabs without reload or a new message and download the original PDF again.

**Expected** — Only published downloads appear. Compare the Agent and scope labels on a proven sandbox export and a legacy thread-only file. A Run target alone adds no project label. Viewing and cancellation do no work. Import permissions are rechecked. Recycle retains files. Missing storage blocks access. Only owner confirmation enables deletion. Cleanup stays visible until confirmed and the published copy survives.

**Evidence** — Download digest, creation counters, source access results, recovery and cleanup state transitions and both users' controls.

## SC-07 — Follow a command across languages

**Scenarios** — Tell waiting for first use from sleeping · Switch language during a project handoff · Explain sandbox activity accurately

**Setup and roles** — Owner and member. Use a new Developer thread with member invited, a shared variant with Tester, and narrow and desktop browser widths. Use outsider in a separate browser profile for denial checks. Keep the synthetic draft “Keep draft 17” while monitoring.

1. Start Off, enable dedicated access, create `hold-create` and `hold` and script an execute call with command `npm install`. Send “Prepare dependencies.” Watch first use and startup. Release creation, then inspect the pending installation. Switch to Simplified Chinese while it waits.
2. Reload a second tab, switch threads and return. Release the command. Repeat with `echo install | cat`, `npm install && echo ok`, redirection, variable expansion and a multiline script. Test input-only staging and cancel a held invocation. Check that the ambiguous command receives only a generic label and stale progress clears.
3. Open recycle confirmation, change language and cancel. Confirm once with `hold-stop` present. Release the barrier, wait for sleep and request another command. Repeat across a shared handoff. Pause the profile. In a separate fresh run set `lose-response` for an unknown outcome, clear it and use owner inspection before acknowledgement.
4. Return to English. Compare the draft, participant choices, pending actions, labels, controls, last reset, idle cutoff, output, paths and synthetic filenames in both languages. Check automatic sleep and profile refresh in a second authorized tab. Use `{"model":"parallel-execute"}` with Developer and Reviewer on separate projects and release held calls in reverse order. Compare `sandbox_phase` identities, sequence and generation. No command phase appears for staging alone.

5. Repeat the held command in a fresh trial. During startup and again during installation disconnect and reconnect both owner and member tabs. Compare `active_operation` in the sandbox inventory and thread snapshot with the current phase event. Hold through one successful renewal. Compare the sandbox revision fingerprint before and after renewal while no other events occur.
6. In the controlled fixture set `{"operation":"reserved-takeover"}` before the next command. Pause before dispatch, replace the Worker attempt while preserving the reserved operation ID and hold before the new phase. Reconnect before and after that phase, then finish and reload. Repeat with `{"operation":"lost-fence"}` and try both read endpoints as outsider.

**Expected** — Phase labels follow evidence in the correct thread. Both authorized readers see the same four fields `id`, `run`, `attempt` and `generation` for the active operation. The field is null after completion or loss of authority over the operation. Only the matching current phase is shown. A changed attempt clears old progress even with the same ID. Activity identity changes trigger refresh, a renewal alone does not, and outsider receives neither snapshot nor activity notification. Only a recognized installer is called installing. Inspection and disabled states explain the next action. No text is lost, translated unexpectedly or leaked into progress. No operation is repeated by rerender or reconnection.

**Evidence** — Matched phase and redacted `active_operation` tuples on both endpoints, member and owner refreshes, denial status, counters, draft and bilingual screenshots before and after recovery.

## SC-08 — Identify a model failure before first use

**Scenario** — Explain a model or web failure before sandbox startup

**Setup and roles** — Owner in an unused dedicated Developer thread. Use the fixture model only.

1. Write `{"model":"timeout-503-503"}` to `scenario.json`. Send “Reply with ready.” Pause on the first model wait, inspect `will_retry` for each attempt and wait for the final failure. Include a zero-delay scheduled retry and a terminal false decision.
2. Reload the thread, check the model attempt sequence, receipts and environment. In a new message use `{"model":"timeout-success"}` with an empty tool script.
3. Compare the earlier and later run after switching languages. Repeat with a legacy bounded failure lacking a component-specific reason.

**Expected** — An initial wait, retry and terminal model 503 are distinct. Recovery clears pending activity. The environment stays waiting for first use. No tool request, web refusal or sandbox startup is invented for a model failure.

**Evidence** — Sanitized attempt sequence, terminal status, generation and zero new operations.

## SC-09 — Reproduce a completed run with failed web tools

**Scenarios** — Explain a synthetic DNS refusal · Explain a model or web failure before sandbox startup

**Setup and roles** — Owner with a web-enabled Developer, a fresh unused dedicated project and no explicit search proxy. Set `{"dns":"synthetic","mode":"system"}` in `scenario.json`. Configure the fixture to return a benchmarking address and its mapped IPv6 representation. Repeat with each family separately.

1. Put the following sequence in `next.json` and send “Use the clock and check current weather.” In a localization run insert a second weather call using the Simplified Chinese name of Beijing. Add two more fetches, one for `https://wttr.in/Beijing?lang=zh&format=j1` and one for `https://api.open-meteo.com/v1/forecast?latitude=39.9&longitude=116.4&current=temperature_2m`, to reproduce the six failed external calls.

```json
[
  ["current_time", {"zone":"Asia/Shanghai"}],
  ["web_search", {"kind":"weather","query":"Beijing"}],
  ["web_search", {"kind":"web","query":"Beijing weather"}],
  ["web_fetch", {"url":"https://www.weather.com.cn/weather1d/101010100.shtml"}]
]
```

2. Let the controlled model complete. Compare the clock, tool receipts and run progress in English and Simplified Chinese. Inspect counts of DNS requests, target dials, external resolver contacts and sandbox operations.
3. Repeat with `{"dns":"public","origin":"503"}`, a restricted literal and a disallowed port, then a legacy `search_unavailable` receipt with no reason.

4. Reload the thread and compare the same receipt in `tool_calls.result`, sanitized `trace_payloads.tool_result` and the UI. In controlled sanitizer tests inject an unknown reason, a valid reason on a provider error and a third-party result with the same key. All three must lose the reason. Check blocked names and addresses stay out of new diagnostics.

**Expected** — The clock works offline. Synthetic resolution denies every external call before any target dial or external DNS fallback. Search retains `search_unavailable`, fetch retains `fetch_destination_denied` and both carry `dns_non_public`. The completed run keeps failed receipts, the UI points to Worker DNS and compute remains unused. Other failures never claim a synthetic DNS cause.

**Evidence** — Redacted error and reason pairs, completed state, translated text and zero contact and creation counts.

## SC-10 — Reject unsafe answers and recover

**Scenario** — Reject unsafe results and recover from resolver faults

**Setup and roles** — Operator and owner. Use controlled transports with `{"mode":"google_doh","dns":"mixed"}`. Use the SC-09 script and a second synthetic fetch of `https://example.com/`. The harness replaces resolver and origin connections with counters.

1. Run with one public and one private address. Change the DNS variant separately to `mapped`, `alias-loop`, `alias-svc`, `nxdomain`, `servfail`, `wrong-question`, `truncated`, `oversized`, `malformed`, `both-empty`, `timeout-aaaa`, `bad-tls` and `resolver-redirect`. Cancel a held lookup. Inspect the action budget and connection trace after each.
2. Choose `public` with origin variants `private-redirect`, `peer-change` and `unsupported-json`. Check that the original public hop can complete but restricted targets receive no HTTP requests. Verify a JSON MIME response stays unsupported for page extraction.
3. Use `public-a-empty-aaaa` and then `public-aaaa-empty-a`. Repeat a valid lookup. Check the approved literal destination, original host and TLS identity, both question types and the redacted resolver parameter names.

4. Repeat malformed addresses, DNS timeout and private answers through nested Exa error groups. Compare direct and grouped receipts after reload. Test a shorter remaining tool deadline, Run expiry and caller cancellation separately.

**Expected** — Unsafe answers fail as a set. Private answers yield `fetch_destination_denied` or `search_unavailable` with `dns_non_public`. DNS timeout yields `fetch_timeout` or `search_timeout` with `dns_lookup_failed`. Other resolution faults yield `fetch_network_error` or `search_unavailable` with `dns_lookup_failed`. Honor shorter deadlines and preserve Run exhaustion and cancellation. A malformed or incomplete lookup reports a bounded resolution failure with timeout semantics where applicable. There is no alternate DNS or proxy retry, leaked response, private contact or fabricated evidence. One complete public family with a valid empty other family works and later requests recover.

**Evidence** — Per-variant outcome matrix, safe reasons, elapsed budget, connection counts and synthetic hostname checks.

## SC-11 — Keep the search proxy independent

**Scenario** — Preserve independent network policies

**Setup and roles** — Operator and owner. Use `{"mode":"google_doh","dns":"public","proxy":"explicit"}` with a recording search proxy stub, mock model and a mock MCP connection. Use the SC-09 script with synthetic success responses.

1. Inspect proxy traffic, encrypted lookup destinations and the clock. Turn the stub off with `"proxy":"unavailable"` and retry. Repeat with only an unrelated ambient proxy using `"proxy":"ambient"`.
2. Supply an extra `resolver` field to search and an extra `proxy` field to fetch. Try a loopback literal, a single-label name, `https://agentos-api.test-1.svc/`, its uppercase trailing-dot variant and `https://agentos-api.test-1.svc.cluster.local/`. Repeat with a public redirect and an alias pointing to each blocked name. Verify zero forwarded queries or connections to these names.
3. Clear only `web`, preserving `conversation` and both file groups. Save, compare a new thread with the original pin and call `current_time` for `Asia/Shanghai` in both. Restore `web` on another version and inspect a new thread. Replay the save with `system_tools` containing only `web_search` and no group list. Expect 422 `invalid_tool` and no new version. Confirm model, MCP and sandbox package configuration remain unchanged.

**Expected** — Both Web tools disappear together and return together on new versions. The original pin retains both. The clock stays available. Only explicit search proxy configuration affects search and weather. Proxy failure has no direct fallback. Fetch remains independently validated. Unauthorized, invalid and blocked inputs are stopped locally. No credentials, tool parameters or unrestricted transport settings appear in the DNS requests.

**Evidence** — Per-destination request counts, version-pinned tool lists, rejected inputs and unchanged service settings.

## SC-12 — Render and validate both Worker pools

**Scenarios** — Select or roll back Worker web DNS · Reject an invalid resolver configuration

**Setup and roles** — Operator with the current chart and Helm. Use only the sample render values for this case.

1. Run `helm template agentos deploy/helm/agentos -n test-1 -f deploy/minikube/render.yaml`. Repeat with `-f deploy/minikube/managed.yaml` appended. Keep each baseline.
2. For each pool append `--set-string worker.webDnsMode=google_doh`, then `--set-string worker.webDnsMode=system` separately. Compare all rendered workload specs and network policies against that pool's baseline.
3. Repeat with `--set-string worker.webDnsMode=""`, `--set-string worker.webDnsMode=" "`, `--set-string worker.webDnsMode=invalid`, `--set-string worker.webDnsMode=https://example.com` and `--set worker.webDnsMode=true`. Run `uv run pytest tests/test_kubernetes.py` to exercise invalid Worker startup outside Helm as well. Mock `shutil.which("helm")` as absent in a focused test. Expect a render helper failure with an installation hint.

**Expected** — Omission and explicit `system` produce identical workload templates. The override reaches all and only Worker containers. Rollback restores the original behavior. Invalid input fails before rollout or serving work. No chart test is silently skipped for missing Helm.

**Evidence** — Render commands, role-to-mode comparison, rejection statuses and focused test results.

## SC-13 — Restore real public access and roll back

**Scenarios** — Retrieve public information on a synthetic DNS network · Select or roll back Worker web DNS

**Setup and roles** — Operator and owner in the isolated live trial, with external DNS approved for public samples, no search proxy, the single `web` group plus `conversation` and a fresh thread. Use the affected network through its normal configuration. If it no longer returns synthetic addresses, record that condition and retain SC-09 as the controlled reproduction.

1. In system mode check the Worker resolver classification for the public providers. Ask “Use current_time for Asia/Shanghai and web_search weather for Beijing. Include the source and observation time.” Record the real tool and model outcomes. Repeat with an Agent without sandbox access.
2. Use the same validated upgrade command and test overlays from `docs/KUBERNETES.md` with `--set-string worker.webDnsMode=google_doh` appended. Wait for all managed or standalone Workers. Verify each effective mode and that the API and sandbox workloads did not roll for this setting.
3. Repeat the weather request in English and Simplified Chinese. Ask “Use web_search for Python zoneinfo documentation” and “Use web_fetch to read https://www.weather.com.cn/weather1d/101010100.shtml”. Also request `https://example.com/` as an independent HTML control. Inspect actual tool calls and receipts. Test a reserved benchmarking literal locally through the protected tool and confirm refusal before contact.
4. Repeat the controlled upgrade with `--set-string worker.webDnsMode=system`. Check service readiness, effective mode and a new public lookup. Verify earlier evidence and assignments remain intact.

**Expected** — Under encrypted DNS, sourced weather includes the location, Celsius units, observation or model time with offset and a source. Search and page results have distinct evidence. Restricted destinations remain blocked. No sandbox is started. Rollback returns the prior DNS behavior. A provider outage, missing tool call or model failure is recorded separately and cannot count as a successful lookup.

**Evidence** — Mode and readiness per Worker, safe DNS classifications, receipts, usage, zero added sandbox operations and rollback result.

## SC-14 — Recycle real compute and keep files

**Scenarios** — Recycle and reopen a project · Find published files without waking compute · Distinguish recycling from data deletion

**Setup and roles** — Owner, member and operator in the isolated live trial. Use OpenSandbox with gVisor, the approved package cache and the office image. Pin the PPTX Skill as in SW-04 in `testcases/add-sandbox-workspaces.md`.

1. In a new dedicated thread ask Developer to create a three-slide presentation comparing 5 and 3, render and validate it, and publish the editable deck and PDF. Save source and a lockfile under the project prefix. Install a test dependency absent from the base image in a temporary path, add a temporary system package absent from the image and start a loopback service. Record file hashes and generation.
2. Inspect the published deck and three rendered pages. Wait for quiescence. Cancel recycling once and verify the service survives. Confirm recycling, wait for sleep and open View files as member. Download and compare the published deck before any further command.
3. Request a new command in the same thread. Compare source and lockfile hashes and check the old service, temporary dependency and extra package before reinstalling anything. Verify a new generation and the same workspace. Restore the dependency and validate the deck again.
4. Stop compute and delete only this disposable project through owner confirmation. Verify cleanup and the earlier download, then release the trial resources.

**Expected** — A new instance keeps the verified project files, pinned image and Skill release. Temporary installation state and processes are gone. Downloading never starts compute. Published files survive owner-confirmed deletion and no unrelated data changes.

**Evidence** — Generation and project identity comparisons, before and after hashes, package and service checks, render receipts, preview inspection, download digest and cleanup status.

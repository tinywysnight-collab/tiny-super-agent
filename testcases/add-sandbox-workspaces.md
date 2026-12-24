# Sandbox workspace acceptance

## Shared setup

Run against the product built for this change. These are planned acceptance steps. Do not record an earlier SDK-only result as a product pass.

- Use the isolated test environment in `README.md` and `docs/KUBERNETES.md`. Reserve a fresh test slot with its own provider workload namespace, local volumes, cache and policy selectors. Use only a disposable schema in `agentos_test` for the API and all test Workers. Keep development and UAT untouched. Check context, namespace, trial ownership and current Worker count before any disruption.
- Use the provisioned `workspace` in the disposable schema for every admin step. Use its provisioned owner as admin, a separate ordinary thread owner, an invited member without admin rights and an outsider. Keep sessions separate. Give the owner a compatible test model with image and PDF input. Create Developer and Tester with identical Skill selections, both file groups and collaboration. Create Reviewer separately and Coordinator with file tools but no execution grant. Enable General for the first three only unless testing disabled mode.
- For SW-02, SW-03, SW-07, SW-08 and SW-11 the planned fixture command from task 6.1 is `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_sandbox.py serve --seed-foreign`. It must create a unique disposable schema, start the test API and Workers there and report test IDs and the isolated URL. Refuse any database except `agentos_test`, reused schemas and unrelated resources. Verify the guard using a rejected DSN stub before connecting. Seed a separate workspace with a unique non-admin login, membership, pinned Agent, task, project, receipt and revision using test fixtures. Keep credentials private. Log in via `POST /api/login` in separate browser profiles, verify each user's own thread opens and the foreign session lacks admin rights. The second workspace needs no admin or public creation route. Stop the fixture to clean up only that trial.
- Use the build and import commands in `deploy/sandbox/README.md` for the image and package service. In both kubectl lookups replace the sample namespace with the reserved proxy namespace. Use only that trial's `osb-packages` Service ClusterIP as `ip` and its matching public certificate as `$context/cache.crt`. Verify validity, IP match and SHA-256 fingerprint. Choose a unique image tag. Build with `podman build --platform linux/arm64 --pull=missing --build-arg CACHE_IP="$ip" -f deploy/sandbox/Containerfile -t "$image" "$context"`, import into the test node and pin the actual imported digest. Bind the profile to that IP, certificate fingerprint and digest. Scope network selectors and package access metadata to this trial. For normal cases use two Workers and an isolated provider with default-deny rules. Use one Worker only where specified. Use synthetic files and an authorized public Git fixture. Never paste service keys or authentication headers into evidence.
- For exact tool sequences or timing faults, use the implementation's test-only controlled model and provider fixtures described in the test guide. Route only the test Workers to these fixtures. Script the named calls, pause at the named barrier, trigger the action, then release it. Expose the call count, durable operation identity, attempt and generation to the tester. Repeat the real-provider cases with actual gVisor and real model receipts. A scripted inability to reproduce an event is an unexecuted check.
- For an API denial, capture a successful operation in browser developer tools, replace only the indicated fields, then replay under the stated test identity using that identity's own session. Verify the resulting product state by refreshing. Redact the session and request body in saved evidence.
- Record build, profile, case ID, date, outcome and any unexecuted actions. After each trial restore policies, release fixture barriers, stop test services and remove only resources bearing that trial's identity. Keep requested evidence before deleting its disposable schema. Report cleanup failures.


## SW-01 — Keep ordinary installations working

Spec scenarios

- `agent-configuration` / Inspect the configuration and the tools actually offered to the model
- `agent-configuration` / Run a short task with the pilot engine configuration
- `agent-configuration` / Grant built-in web search to a new version
- `kubernetes-deployment` / Enable or disable the local integration
- `postgresql-storage` / Upgrade with occupied virtual paths
- `agent-configuration` / Identify the tools available to a new Agent
- `kubernetes-deployment` / Migrate a drained deployment explicitly
- `kubernetes-deployment` / Refuse an incompatible rollback with queued work
- `postgresql-storage` / Skip held work without consuming an attempt
- `workspace-skills` / Read a script bundle on a disabled deployment

**Setup and roles**  Operator and admin, feature off. Prepare disabled A and enabled B from the same generation-2 revision and use the trial database, schema and key settings from `docs/KUBERNETES.md`. Use a separate offline operator job with the generation-2 image. The planned CLI below uses the full executable name. For the image entrypoint pass only the arguments after `agentos`. On the previous build create a legacy Agent with all five groups, a single fixture business tool and no sandbox. Write private markers at /workspace/legacy.txt and /shared/legacy.txt before allocating these new roots in the upgrade fixture.

1. Record the pinned version, task ID, private markers, current shared prefix and conversation. Close admission, drain and stop all old APIs and Workers. Verify a backup and key. Inspect `agentos init --help` and the rendered Helm hooks. Check that `agentos init --migrate-generation-2 --check-only` fails argument parsing. In isolated fixture copies try missing, duplicate, initializing and unsupported markers and verify no changes.
2. On the drained test schema inject a transaction failure before marker publication. Run `agentos init --migrate-generation-2` and check that the original generation remains ready. Remove the fault and run the same command twice. Compare origin, row counts and schema markers. Start disabled generation-2 release A with two Workers. Record its Helm revision as REVISION_A.
3. Submit “Plan a two-step lookup, call the fixture tool and ask which region to use.” Inspect offered tools and receipts. Answer “East” after a Worker replacement.
4. Save a new version without web, compare its catalog with the original, then re-enable web on another version. Try an ungranted invocation. Try to register a colliding built-in tool name.
5. Compare the 22 default operations on a new General Agent without external grants or peers with the inventory and `tool_search`. Inspect `context_info` with execution disabled. Try enabling a separate release with a missing provider reference.
6. As admin on A, publish the clean `examples/pptx/` ZIP as in SW-03. Pin it on a file-authorized Agent with no project. Ask it to summarize the procedure. Inspect `read_file` on SKILL.md, requirements.txt and scripts/generate.py under the discovered root, try a write there and compare the tool list and provider counts.
7. Follow the upgrade and rollback commands in `docs/KUBERNETES.md` with generation-2 bundles A and B built from the same source revision with distinct tags. Check the manifest, chart annotations, admission hook and live marker. Run `sh "$QA" check-upgrade "$BUNDLE_B/release.json"` and upgrade with B enabled. Grant a fresh Agent, create a project and publish a download.
8. On B prepare a separate idle assigned thread H. Pause Worker claims. In three independent threads queue X with a granted project and no script, Y with a granted project and the PPTX Skill and Z with only the same Skill and no project. Inspect the persisted targets. Try generation-1 preflight, its `init --check-only` hook and old Worker startup against the upgraded database. Check attempts and tool counts. Never bypass a rejected gate.
9. Freeze grants, reconcile and stop compute. Run `sh "$QA" check-rollback "$BUNDLE_A/release.json" "$REVISION_A"` and roll back to A. Resume claims. Submit an ordinary follow-up to H asking which tools are available. Compare X, Y, Z and H, the retained project and the download. Restart a disabled Worker and repeat the queue inspection.
10. Re-enable B, recheck eligibility and observe X and Y. Repeat the held-work trial with one assignment replaced before re-enabling. Check the original target and replacement provider counts.

**Expected**  Old state survives. The old thread retains its grants, core tools and private files. No shell, implicit claim or model-visible provider configuration appears. New web grants affect only new versions. Invalid configuration fails visibly with no host fallback. The failed migration leaves generation 1 intact. Repeat migration leaves one ready generation-2 marker with the original origin. All old targets fail before claiming. Only the explicit migration mode performs the transition. No Helm hook uses that flag. A reads the pinned text, denies Skill mutations and responds without execution or allocation. X and Y retain their original targets and remain queued on A without consuming attempts, leases or budget. Z and H have no target and complete without execute. H reports `sandbox_unavailable` for its retained assignment. Project data and the download survive. B can claim eligible held work once and cannot dispatch a stale binding to the replacement.

**Record**  Pre/post IDs and prefix, migration results, marker and origin, CLI and hook checks, manifests, gate outputs, queue targets, leases, attempts, virtual reads, tool lists, failed request, provider inventory and restart evidence.

## SW-02 — Pin execution and select a mixed roster

> For the current single-switch Agent sandbox grant (`sandbox_enabled`), simplified thread-inspector project controls, retained-project history reuse, and approved HTTPS profile gating, also run [simplify-sandbox-controls.md](simplify-sandbox-controls.md) (`SC-01`..`SC-14`) and [enable-approved-sandbox-https.md](enable-approved-sandbox-https.md) (`AH-01`..`AH-05`).

Spec scenarios

- `agent-configuration` / Save a version without widening existing access
- `agent-configuration` / Reject invalid sandbox settings
- `multi-agent-threads` / Configure a mixed roster
- `multi-agent-threads` / Reject incompatible participants or inputs
- `multi-agent-threads` / Separate roster rights from project management
- `multi-agent-threads` / Assign an existing Channel participant

**Setup and roles**  Admin, owner and member. Use a sandbox-enabled test release. Keep an earlier ungranted thread open.

1. Enable the General revision on Developer. Save an unrelated model edit, then try keeping the grant while turning off file write. Repeat the grant request as a member and with an unknown revision.
2. Create a thread selecting Developer, Tester, Reviewer and Coordinator. Observe defaults. Assign Developer and Tester to shared, Reviewer to dedicated and Coordinator to none. Confirm the sharing notice.
3. Attempt to bind Reviewer simultaneously to both projects. Substitute the fixture's foreign project ID into a valid local owner request. Repeat a valid local request as the foreign user, then as the invited member. Try adding an Agent pinned to a different Skill release.
4. As the invited member, invite another eligible Agent via `POST /api/threads/{thread}/agents` and inspect its assignment. Try to assign or recycle a project directly. Leave removal to SW-11.
5. In an isolated Channel fixture create a thread from an unmapped event and inspect the provisioned fallback owner and initial assignment. Repeat with a mapped ordinary owner. Attempt assignment as a different admin, then as each recorded owner with current access.
6. Turn off the grant and both file groups together on a new Developer version. Check the earlier threads, new threads and a fresh automatic routing submission.

**Expected**  Eligible explicit selections start dedicated. Ineligible, newly invited and automatically routed participants start unassigned. Invalid combinations return 422, unauthorized project management 403 and inaccessible thread reads 404 with no foreign data. Member invitations still succeed. Both Channel threads start unassigned and only their authorized recorded owners can assign. A compatible group is saved once, incompatible changes preserve it and offer an isolated project. Existing version grants remain stable.

**Record**  Version and assignment IDs, alternative profile rejection, effective tools, owner confirmation and refreshed roster.

## SW-03 — Publish a reusable procedure

Spec scenarios

- `workspace-skills` / Review a new release
- `workspace-skills` / Reject an invalid archive
- `workspace-skills` / Preview a skill compressed with macOS Finder
- `workspace-skills` / Preview the complete PPTX bundle
- `workspace-skills` / Fail closed during preparation
- `workspace-skills` / Enforce source locations, dependency formats and upload limits

**Setup and roles**  Admin and ordinary member. Prepare ZIPs from the four source files under `examples/pptx/`, using a single pptx folder. Prepare variants containing Finder metadata, missing SKILL.md, duplicate path, traversal, symlink, executable mode, binary, oversized source and two manifests. Use the provisioned workspace in the disposable test schema.

1. Preview the clean ZIP. Inspect code and dependency text. Add a harmless comment to generate.py and send those changed bytes with the first preview digest.
2. Publish the unchanged preview twice. Compare a Finder ZIP with .DS_Store and __MACOSX metadata. Inspect the release as a member and attempt both privileged requests.
3. Preview each invalid archive, switch the UI language during an error and inspect the catalog. Observe that preview submitted no provider operation.
4. Preview a valid bundle containing scripts/lib/helper.py, nested .js, .mjs and .cjs source and root package.json and package-lock.json with empty objects. Try helper.py at the root, scripts/config.json, a nested package.json, a malformed root object and a root JSON array, one change at a time.
5. Submit a 65-entry archive, a small compressed ZIP expanding to 2 MiB plus one byte and a request body of 2 MiB plus one byte. Use the foreign non-admin session to try preview. Confirm the catalog remains unchanged.
6. Pin release one and publish the changed script as release two. Try reading an unbound release and force a package request to a denied source in the isolated runtime.

**Expected**  Changed bytes invalidate preview, identical content deduplicates, Finder noise is ignored, unsafe content is rejected with specific feedback and member mutations return 403. Safe nested source and both valid root objects preview. Misplaced or malformed files, unsafe entries, excess entries and excess expansion return localized 422. Excess streamed size returns 413 before parsing. The foreign user receives 403. No code executes during ingestion. A denied install or unbound read cannot change permissions, releases or the image.

**Record**  Digest comparisons, script preview, localized rejection codes, version bindings and zero execution count during upload.

## SW-04 — Run the bundled PPTX example end to end

Spec scenarios

- `workspace-skills` / Use the pinned release without rebuilding an image
- `thread-files` / Deliver a project presentation and its proof
- `thread-files` / Reject an unsafe project export
- `agent-context` / Evaluate a sandbox result without executing it again
- `thread-files` / Inspect a rendered deck without widening access

**Setup and roles**  Admin pins the earlier PPTX release on a new Developer version. Owner starts its dedicated project on the real office image. Use the sample brief from `examples/pptx/SKILL.md` and an input variant with localized titles in Simplified Chinese. Enable native image and PDF input first. Prepare separate controlled connections for PDF text only and disabled media.

1. Ask the Agent to create a three-slide deck with the two supplied values 5 and 3. Include a standalone line `/verify Confirm a successful render and publication of the editable deck from receipts`. Check the bound script help, installation from requirements.txt and the commands in the Skill. Run from its discovered directory. Attempt to write into that Skill.
2. Generate /workspace/output/deck.pptx, check three pages and a distinctive title, and call `read_file` on /workspace/review-v1/slide-1.png, slide-2.png, slide-3.png and deck.pdf under that review directory. Check separate media receipts and inspect every preview for missing glyphs, overlaps, clipped text and wrapping. Confirm the reads create no thread files. Open the PPTX in a compatible editor and change one chart value in a local copy. Inspect the embedded CJK font in the localized PDF. For the bundled generator, unzip the PPTX and inspect the Latin and East Asian typefaces on the text runs and both chart axes and data labels. Run `deploy/sandbox/check-pptx.sh` as described in `deploy/sandbox/README.md`. When available, check line breaks and chart labels in the recipient's PowerPoint client and record the client version.
3. Export the original deck and its PDF through export_file. Record hashes. Edit the project version, recycle, reload and retry the completed export call. Download as a member and then attempt as the outsider.
4. Try exporting a disguised ZIP renamed to .pptx, a macro-bearing rejection fixture, a 5 MiB plus one byte file, a symlink and a file changed at the capture barrier. Expire the publishing lease on another run. Retry with a valid new file.
5. In controlled runs repeat the PDF read with extraction only and then with disabled media. Read a JPEG, a 4,001 by 4,000 pixel PNG compressed below 5 MiB, a 51-page PDF, a 5 MiB plus one byte image and plain text containing `_agentos_media_marker`. Replay a reference under another scope. Change the file or revoke access between read and model delivery.
6. Inspect the read-only grader's `/tool_receipts/` for the evaluated Run. Compare the command and project export receipts with the trace and a separate Run. Force a grader request for the live project or shell and compare provider calls before and after.

**Expected**  Only the bound scripts execute through execute, with no system install or image rebuild. The generated deck references Microsoft YaHei for text and chart labels. The Ubuntu sandbox proof uses embedded regular and bold Noto Sans CJK SC subsets. The deck is editable, previews match the PDF, the mount rejects writes, and only selected deliverables appear once. Download hashes stay fixed. Unsafe or stale exports fail without creating a file. A corrected new request works. Valid native media reaches only its authorized model. Extraction yields bounded text only. Disabled, forged, stale and oversized cases supply no unauthorized content or thread file. Marker-like text stays text. Grader evidence is at most 4 KiB per receipt and contains only safe status and artifact metadata. No shell, raw streams, foreign evidence or live access reaches the grader.

**Record**  Real model and command receipts, release and image digests, font and embedding checks, rendered pages, media policy results, bounded grader receipts, provider counts, output hashes, denial results and download count.

## SW-05 — Use a single project tree safely

Spec scenarios

- `sandbox-workspaces` / Round trip a file through tools and a command
- `sandbox-workspaces` / Reject unsafe or mixed edits
- `agent-context` / Compare discovery with the callable tool list
- `watchdog` / Preserve an assigned route through path preflight
- `sandbox-workspaces` / Inspect a large project without decoding binary artifacts

**Setup and roles**  Owner and Developer with a dedicated project. Use the collision fixture with a preexisting private /workspace/legacy.txt and record the advertised alternate prefix as P.

1. Use write_file to create P/src/a.txt containing alpha. From project cwd run `printf 'beta\n' >> src/a.txt`. Restart the Worker. Use ls, glob, grep and read_file to find beta. Read the private legacy marker separately.
2. Edit beta to gamma, apply a two-file project patch and verify both files from execute. Delete the second file and verify absence.
3. Try a patch with a stale second hunk, then one mixing a project file and /shared/note.md. Try traversal, a symlink to /tmp, a named pipe and a hard-linked file through project file tools.
4. Use the fixture to interrupt a project patch after its first staged replacement. Reopen and check recovery before a second operation. Run a valid private plus shared patch without project access.
5. With the controlled model inspect `tool_search` and `context_info` as Developer and its eligible helper before first allocation in another collision fixture. Repeat after execution, recycle and rebuild. On separate fixtures start fresh turns after unassignment, authorization revocation, an administrator pausing the profile on enabled B, and another origin quarantining the project. Compare actual tools, context results and provider counts. Use SW-01 thread H for the deployment-disabled case.
6. For each retained blocked assignment try ls on P, then read_file, glob and grep under P in active and observe modes. Compare the project receipts with an unrelated unmounted /absent-repo lookup. Read the private /workspace/legacy.txt marker separately. Confirm a previously advertised path gives no project information after revocation.
7. On the usable fixture create 2,001 source entries, another directory with three 4 MiB logs, node_modules and .venv trees, a 5 MiB plus one byte log and deck.pptx. Try ls, glob and grep at the large roots and a direct read of the oversized log and the deck. Inspect counters and retry against P/src/a.txt.

**Expected**  Project tools and shell agree. The legacy marker remains private. Failed edits never expose a partial set through platform operations. The interrupted patch is recovered or quarantined until reconciled. Cross-root writes fail before mutation. Existing transactional virtual patches remain usable. Inspection never allocates. Only usable scopes discover execute, physical /workspace, generation and reset status. New turns for both Developer and its helper can discover tools and answer under a temporary block. Retained assignments expose their own P and mode with `sandbox_unavailable` for a pause or `sandbox_quarantined` for uncertainty. File calls receive the same reason with no `path_correction` and no project I/O in either mode. Only the genuine repository miss receives active scope correction. Unassigned and revoked users have no project route. No storage or provider identity appears. Visits stop at 2,000 entries, grep inspects at most 10 MiB, recursive scans skip dependency trees and text search skips binary and oversized files. Text and listing responses stop at 32 KiB with truncation guidance. Unsupported binary or oversized reads give recoverable notices. Narrowed source reads succeed.

**Record**  Paths, per-step receipts, before and after hashes, recovery disposition, effective tools, roots, per-mode receipts and correction spans, scan counters and unchanged private marker.

## SW-06 — Keep inputs and shared publications scoped

Spec scenarios

- `sandbox-workspaces` / Publish a text revision without clobbering a peer
- `thread-files` / Turn a data attachment into a downloadable report
- `thread-files` / Deny a protected export and retry with a working file
- `thread-files` / Export a collaborative /shared/ report after peer edits
- `thread-files` / Stage selected files and preserve originals
- `sandbox-execution` / Stage duplicate display names without a shell

**Setup and roles**  Owner, Developer and Tester share a project. Use two accepted messages each with input.csv, containing A,7 and B,11 respectively, a scoped generated image, an extraction-only PDF reader and an unbound upload.

1. Read each CSV with `read_file` using its advertised path. In the following `execute` request replace A and B with the real source IDs and substitute the resolved attachment prefix if needed. Submit without a command.

   ```json
   {"inputs":[{"source":"/attachments/A/source.csv","destination":"a/input.csv"},{"source":"/attachments/B/source.csv","destination":"b/input.csv"}]}
   ```

2. Inspect the ordered mappings, IDs and digests. Use `edit_file` on P/inputs/a/input.csv and P/inputs/b/input.csv where P is the advertised project prefix. Compare /workspace/inputs/a/input.csv and /workspace/inputs/b/input.csv from the shell and compare the untouched original downloads. On an empty trial tree try duplicate destinations, traversal, an unauthorized second input and an empty request. Try staging the generated image in a group lacking common access, then after an authorized read in a dedicated project.
3. Try a peer-only image, unbound upload, restricted raw PDF and a file ID from another thread. Try exporting a Skill and a URL.
4. Write /shared/summary.md containing `total 18`. As Developer call `read_file` on the shared path, inspect its checkpointed revision and submit this `execute` request using the resolved shared prefix.

   ```json
   {"inputs":[{"source":"/shared/summary.md","destination":"brief/summary.md"}]}
   ```

5. Verify the returned paths P/inputs/brief/summary.md and /workspace/inputs/brief/summary.md. Edit the staged project copy to `total 18 checked`. Have Tester read and change the shared original to `total 18 reviewed`. Replace the Worker and resume Developer without rereading shared text. Attempt a shared `edit_file` replacing `total 18` with `total 18 checked` using the existing arguments. Inspect both copies before any reread using the test inspector.
6. Explicitly reread the shared original as Developer. Replace `total 18 reviewed` with `total 18 reviewed and checked` on the shared path. Inspect revision history.
7. Export the final shared Markdown and a private text report. Edit both working files, refresh and download again. Repeat read and export with an unauthorized account.

**Expected**  Inputs remain distinct and originals unchanged. Staging alone has a receipt and no shell invocation. Invalid batches leave no copies. Only authorized bytes are transferred. No protected export succeeds. No explicit revision parameter is needed. The stale edit returns `shared_file_conflict`, preserving the reviewed shared text and the checked project copy. Only the deliberate merge after reread advances the shared revision once. Snapshots remain immutable and access-controlled.

**Record**  Scoped read IDs, copy paths, denial receipts, revision sequence, report value and download hashes.

## SW-07 — Hand off a live service without blocking

Spec scenarios

- `peer-result-waits` / Test a live service with one Worker
- `peer-result-waits` / Resume after expiry or revocation
- `interface-localization` / Switch language during a project handoff
- `peer-result-waits` / Revoke a Channel initiator during work or handoff

**Setup and roles**  Owner, Developer and Tester in a compatible shared project, one active Worker. Arrange an unrelated ready thread. Use the test idle clock.

1. Write index.html with HANDOFF-42. Start `python -m http.server 8080 --bind 127.0.0.1` in background from the project and wait for HTTP readiness.
2. Ask Developer to invoke mention_agent with Tester and wait=true. Have Tester run `curl -fsS http://127.0.0.1:8080/` and write result.txt. Queue a request in the unrelated thread.
3. Switch to Simplified Chinese with an unsent draft. Resume Developer and check result.txt. Repeat with an ask_user wait that lasts past idle expiry. Answer and switch back to English.
4. Repeat in the consent fixture with access revoked while parked. Inspect the original Run budget, consent and resulting dispatches.
5. In the trial Channel fixture use repository demo/billing and an owner-assigned shared project. Initiate as mapped member gb2 with no other rights. Pause at command renewal, remove gb2 from the trial repository in the isolated `AGENTOS_CHANNEL_MAP` file, release the barrier and delay the provider result. Inspect renewal, termination and delivery.
6. Restore mapping, reconcile any unresolved effect and start a fresh handoff. Remove gb2 during the retained wait, trigger the retention check, attempt resume and restore the mapping. Count provider calls and late deliveries.

**Expected**  The single Worker processes Tester and unrelated work. The live response contains HANDOFF-42. Developer receives the result once. A rebuilt instance reports lost service state, while revoked access prevents reconnection. Parked time is excluded. Channel revocation fences live and retained work, stops renewal, retires the instance, cancels waits with `channel_access_revoked` and suppresses late results. Inconclusive effects stay quarantined. Restoring the mapping alone never dispatches work. Switching language preserves drafts, paths, history and operations.

**Record**  Instance generation, service handle, wait and ownership timelines, localized screenshots, Channel cancellation code, renewal history, provider counts and budget deltas.

## SW-08 — Fence simultaneous access and delayed results

Spec scenarios

- `sandbox-execution` / Compete for project access
- `postgresql-storage` / Race creation and receipt publication
- `postgresql-storage` / Preserve queue progress during slow provider calls

**Setup and roles**  Operator with two Workers, the mixed roster and an unrelated dedicated project. Use a controllable provider with creation and execution response barriers.

1. Simultaneously request first writes from Developer and Tester. Delay the first create response and inspect both the provider and persisted generation. Release the barrier.
2. Hold a command after it writes START but before END. Queue a same-project helper write and an unrelated project command. Observe unrelated progress, then release the first writer and retry any busy response.
3. Expire the first holder at the publication barrier. Reclaim on the other Worker, then allow the original response to return. Open the local thread and receipt as its authorized member. Replay the same lookup in the foreign session from shared setup. Verify 404 for the local thread and no receipt data. Confirm the foreign identity can still read its own seeded task.

**Expected**  One project generation and one writer win each race. No interleaved foreground markers or blocked unrelated claim occurs. An expired result cannot publish, and no foreign receipt is visible. Bounded busy responses can be retried.

**Record**  Provider creation count, ownership timeline, marker sequence, queue timings, receipt count and denied lookup.

## SW-09 — Attribute and limit shell commands

Spec scenarios

- `sandbox-execution` / Run an attributed command
- `sandbox-execution` / Refuse forged execution
- `sandbox-execution` / Time out or cancel a command
- `watchdog` / Continue a different turn during project quarantine

**Setup and roles**  Developer and Tester in shared project A, Reviewer in dedicated B on the same thread, Coordinator without a grant and the controlled model. Use a test timeout of two seconds for the slow command. Seed a private note for Tester and a shared /shared/status.md marker. Record the logical prefix P and the starting alert count.

1. Run `printf 'stdout-ok'; printf 'stderr-ok' >&2; exit 17`. Run a second command printing 40,000 harmless characters to each stream and a synthetic redaction marker. Inspect the execution log and trace.
2. Run `sleep 20` with the two-second limit, then cancel a separate slow call. Repeat with the stop response withheld. Inspect pre-model precedence while the mutation is in flight and when the origin records an unknown outcome.
3. Start independent turns for Tester and for Developer with a new origin. Call `tool_search` and `context_info`, read /shared/status.md and have Tester read its private note. Ask Tester and its helper to list P, read P/status.txt and write P/check.txt. Inject a stale `execute` through the controlled model after quarantine. Ask for a text explanation of the block. Request an unrelated command in B. Compare tool receipts, provider calls and `#observability` with initial counts.
4. Confirm termination, complete owner inspection and acknowledgment for any unknown effect as in SW-10, then try a corrected command in a fresh Run. Force a forged execute from Coordinator and a helper request specifying a peer ID, host mount or proxy override. Observe provider call counts.

**Expected**  Separate streams, nonzero status, timing, bounded excerpts and truncation are visible with correct attribution. The test secret is redacted. Timeout and cancellation distinguish confirmed termination from uncertainty. The in-flight write defers Watchdog intervention. Only its original Run terminates with `tool_outcome_unknown`. Fresh turns can use their own authorized non-project tools and reply. Search omits execute. Project operations by both peers and helpers, including the injected command, return `sandbox_quarantined` at acquisition without dispatch or `path_correction`. The active count rises once and B stays usable. Forged calls never reach the provider.

**Record**  Origin IDs, model calls, private and shared read outcomes, bounded receipts, durations, redaction result, cancellation evidence, refusal reasons and counts.

## SW-10 — Recover without duplicating side effects

Spec scenarios

- `sandbox-execution` / Handle provider failure and uncertain creation
- `sandbox-execution` / Recover after a Worker dies
- `postgresql-storage` / Reuse a call ID across attempts and nested calls
- `sandbox-execution` / Clear an alert without retrying the uncertain effect

**Setup and roles**  Operator, two isolated Workers and the fault fixture. Reset the fixture and use a new project for each branch. Record provider operation and instance counts.

1. Drop the first create response after allocation. Retry access once while discovery is unavailable and again after restoring it. Then test an unavailable pinned image.
2. Execute `printf 'once\n' >> counter.txt`. Stop the claiming test Worker after durable completion and before checkpoint delivery. Allow takeover and count lines and receipts. Submit different arguments in the identical logical slot. Reuse that tool call ID in another model turn and in two distinct child invocations with separate marker files. Compare slot and digest evidence.
3. On a fresh shared project A stop the Worker after dispatch but before a durable outcome. Make command status inconclusive, advance the lease clock, attempt rerun and release a delayed old response. Withhold stop confirmation. Attempt acknowledgment as a member and prematurely as owner. Repeat SW-09 step 3 for Tester, its helper and dedicated B. Leave Developer's failed origin as its latest Run. Confirm that Tester's model can reply, project calls report `sandbox_quarantined` without `path_correction` and the active alert remains.
4. Confirm the old instance is gone. Inspect the read-only project revision as owner. Try a stale acknowledgment, then acknowledge the inspected incident twice with the same request ID. Check active counts and audit history. While this failed Run is still the latest for its Agent, retry `POST /api/tasks/{task_id}/rerun` with the failed Agent's `agent_id` and a fresh `request_id`.
5. Submit a new deliberate command and check the old origin's rerun guard through the fixture inspector. Trigger an unrelated ordinary pending write in a separate thread and check its baseline Watchdog outcome. Revoke the profile before another call.
6. Use a fresh project, an owner and a parent Agent with `execute` and `task`. Configure a controlled model transport as in `tests/test_deep_worker.py::test_question_answer_and_queued_context_survive_retry`. Have the parent run `echo one >> /workspace/marker` and delegate a city question to the general-purpose child. Queue “Please use Celsius” before the child calls `ask_user`. Submit a two-line city and district answer twice using the same request ID. Return HTTP 503 on the first three model requests after answering. Wait for the failed Run. Send “Try again” in the same thread, process it with a new Worker and allow the child to complete. Have the parent execute `wc -l < /workspace/marker`. Inspect the four child requests, the thread and the project operation records.
7. In an isolated test schema run `uv run pytest tests/test_checkpoint_rerun.py::test_interleaved_parent_and_child_writes_rollback_independently tests/test_deep_worker.py::test_question_answer_and_queued_context_survive_retry tests/test_delegation_runtime.py::test_concurrent_subagent_questions_resume_out_of_order_and_across_worker_restart`. This forces a parent write while the child is saving its answer and checks takeover after lease expiry.

**Expected**  Discovery adopts at most one verified allocation. Missing image or revocation yields no downgrade. Proven completion is replayed once with one line. Changed input at the same slot conflicts without dispatch. Distinct turns and children succeed independently. Non-owner, premature and stale acknowledgments fail. Only the first valid acknowledgment changes state. Active counts return to baseline and the preserved incident still blocks rerun with HTTP 409 `rerun_write_outcome_unknown`. The new command succeeds and legacy pending-write checks remain intact. An unknown effect stays blocked from replay, late publication fails, and only a new authorized operation can continue after reconciliation.

Each resumed child request contains one tool result with the exact submitted answer and one separate supplement. Only the fourth includes the retry prompt. The answer appears once in the thread. The two successful command receipts belong to the same generation and the marker contains one line. After an interrupted attempt the replacement Worker sees the original question, with no discarded answer or error left in the checkpoint.

**Record**  Child request order, counts of answers and supplements, thread status transitions, marker count and checkpoint test results. Barrier positions, operation keys, generation, receipt and line counts, conflicting digest rejection, rerun denial, acknowledgment, alert deltas, stored origin guard and revocation status.

## SW-11 — Change membership and copy a frozen revision

Spec scenarios

- `sandbox-workspaces` / Review a frozen selection or start another thread
- `multi-agent-threads` / Change the membership of a live project

**Setup and roles**  Owner of two same-tenant test threads, shared Developer and Tester, dedicated Reviewer, outsider and a foreign tenant. Use synthetic files public.txt with REV-A and private.txt with OMIT.

1. Publish only public.txt as an immutable selection. Start Reviewer with that baseline. Verify REV-A, attempt to overwrite it, write a note outside it and check that private.txt and the source service are absent.
2. Seed the second thread from the selection. Change its copy to REV-B and confirm the source still reads REV-A. Modify the live source and verify the frozen selection has not changed.
3. As local owner substitute the seeded foreign revision ID into a copy request. In the foreign browser attempt to copy the local selection into the seeded foreign project. Try a mismatched local revision and a copy with source membership revoked at the final barrier. Inspect the destination for partial files.
4. In a fresh authorized thread have the invited non-owner member remove Tester during a delayed operation via `DELETE /api/threads/{thread}/agents/{agent_id}`. Try a stale publication and a new call. Invite Tester again, inspect its pinned version and verify that access requires a new owner assignment.

**Expected**  Only selected data crosses scopes. A frozen baseline rejects edits. A fork is independent. Unauthorized copies leave no exposed destination. Member removal fences calls and stops old access before reuse. It preserves retained data and does not grant the member assignment rights. Re-invitation alone restores no project.

**Record**  Revision digest, authorized and denied paths, source and destination hashes, old instance termination and roster history.

## SW-12 — Recycle compute and retire storage separately

Spec scenarios

- `sandbox-workspaces` / Recycle and reopen a project
- `sandbox-workspaces` / Lose or delete a volume
- `sandbox-workspaces` / Report the state of an assigned but blocked root
- `sandbox-execution` / Observe idle expiry and recovery
- `interface-localization` / Distinguish recycling from data deletion
- `postgresql-storage` / Reconcile temporary claims after a failed setup

**Setup and roles**  Owner and non-owner, disposable project and operator-controlled test inventory. Use an injected clock or the full 15-minute idle period. Test missing storage by withholding the known binding in the isolated fixture.

1. Chat without tools and inspect allocation count. Create app.py and a lockfile, a /tmp marker, an ephemeral Python installation, a temporary Node build tree and a background service. Deliver a supported file. In a disposable test with its own inventory relay, record the live generation and expiry. Stop only that relay. Request a command that imports the installed package and appends one line to a fresh marker file. Confirm the request fails before dispatch, then restore the relay and retry. Inspect the marker and compare the generation. For the controlled HTTP variants run `uv run pytest tests/test_sandbox.py -k 'inventory_transient or inventory_outage or inventory_no_retry or attestation_close_reset'` with an isolated test database.
2. Inspect the owner and member controls in both languages. Cancel a delete confirmation. Recycle while idle and reopen. Repeat after idle timeout. Compare volume identity, generation, processes and default packages.
3. Withhold the original binding on the next reopen. List the assigned prefix P, then try read_file on P/app.py, glob and grep under P. Repeat in active and observe modes. Inspect `context_info`, `tool_search`, correction spans and provider inventory. Restore the original verified binding, reconcile and retry at the same P. Compare app.py with its saved hash. On an isolated project interrupt preparation after provisioning a Skill claim and then a baseline claim. Capture a snapshot with scratch storage. Compare the primary read-only attachment with the separate claim records.
4. Simulate a same-name replacement UID in the trial inventory and run reconciliation after detachment. Inspect pending cleanup and confirm the replacement and unrelated project remain intact. Restore the actual inventory, retry and observe generation-specific claims after recycle. Disable the operator cleanup job for this trial.
5. Confirm deletion for that test project as owner. Attempt access while pending. Restore cleanup, verify that only its recorded claims disappear and retrieve the published file.

**Expected**  Chat creates no instance. A transient inventory outage before dispatch leaves the original expiry in place and releases the writer. A successful retry revalidates access, keeps the generation and package and appends exactly one line. A lost result after dispatch still requires investigation. Recycle and expiry preserve source, lockfile and delivery, discard disposable dependencies and processes, and signal reset. Missing storage returns `sandbox_volume_missing` at the root and below it. Context retains the caller's P and reason, search omits execute, and neither mode emits `path_correction`, creates a replacement or reports an empty tree. Recovery restores the same hash and authorized tools. Cancellation has no effect, members cannot delete, and failed cleanup is visible through confirmation. A remounted primary has an attachment without a second ownership record. Detached scratch, failed staging and retired generation claims are reclaimed by verified UID. UID mismatch stays pending and cannot delete a replacement. Final confirmation leaves zero owned primary or ancillary claims and preserves other projects.

**Record**  Allocation count, check attempts and timings, generation, expiry, marker line count, status screenshots, per-mode error receipts and correction counts, claim purposes, generations, UIDs, attachment records, cleanup transitions, source hashes, reset notice and final download.

## SW-13 — Verify the real runtime and network policy

Spec scenarios

- `kubernetes-deployment` / Inspect the running environment
- `kubernetes-deployment` / Exercise permitted and denied destinations

**Setup and roles**  Operator with an isolated minikube provider and the image described in `deploy/sandbox/README.md`. Set up a controlled disallowed endpoint and an unrelated internal echo service. Use packages-only, separate approved HTTPS and unlabelled controls.

1. Inspect the test Pod and CRI runtime using the operator identity. Check UID, CPU and memory, volume mounts, security context, service account token absence, LibreOffice version and font selection. Inspect the API and Worker service accounts.
2. Use ordinary apt update, pip install -r requirements.txt from the PPTX Skill and npm install is-number@7.0.0 in a scratch directory. Check the imported package values. Try direct access to the test endpoints and both proxies from the unlabelled control.
3. Attempt `git clone --depth 1 https://github.com/octocat/Hello-World.git` in a new temporary directory under each policy. Test an unlisted host. Revoke general proxy access, confirm the old instance is retired and repeat.
4. Use a test-only unavailable gVisor configuration. Start a new project, then restore the approved profile and retry.

**Expected**  Only runsc with the approved limits and mounts is used. The application lacks Pod creation rights. Chinese fonts and Impress work before installation. Packages succeed through the cache, only approved Git access works and the denied paths fail. Runtime failure never starts an ordinary container.

**Record**  CRI handler, sanitized limits and mount evidence, CLI versions, package checks and proxy allow/deny records.

## SW-14 — Recover downloaded packages after proxy replacement

Spec scenarios

- `kubernetes-deployment` / Replace the package proxy
- `kubernetes-deployment` / Verify an isolated package route

**Setup and roles**  Operator with a trial-only Squid deployment, local cache claim and two clean authorized sandboxes on the same node. Use a known cacheable apt deb, python-pptx 1.0.2 wheel and is-number 7.0.0 tarball. Record the approved URLs and hashes in the test fixture.

1. Follow shared setup to build a separate image for the trial Service. Try activating its profile with the global image and then with a mismatched fingerprint. Verify rejection before dispatch. Activate the matching image, record Service UID and ClusterIP, and inspect Ubuntu sources, pip config, npm registry, trust and NO_PROXY.
2. Select a cacheable package and version from the trial's Ubuntu index as DEB. From a fresh empty directory run `apt-get update`, `apt-get download "$DEB"`, `python -m pip download --no-deps --only-binary=:all: python-pptx==1.0.2` and `npm pack is-number@7.0.0`. Use the configured defaults. Confirm successful downloads and hashes. Correlate requests with only the trial proxy's logs and record the cache claim UID.
3. Recreate only the trial cache Pod with the same claim, Service, IP, public certificate and pinned sandbox image. Confirm a new Pod UID and a ready process. Use a second fresh sandbox to repeat the three requests with empty client caches.
4. Inspect hits and any index revalidation. Repeat with a synthetic Authorization header, then POST to the test package endpoint. Inspect mounts in the two project Pods.

**Expected**  Both mismatched revisions fail activation. Package requests reach only the trial proxy. Three matching files are served from retained cache after replacement. Index checks are permitted. Credential-bearing requests and uploads are refused. Neither project can mount the cache. A missing cache can be repopulated without affecting project storage.

**Record**  Image digest, IP, certificate fingerprint, before and after proxy UIDs, Service UID, cache UID, per-file status and digest, rejected requests, mount separation and cleanup.

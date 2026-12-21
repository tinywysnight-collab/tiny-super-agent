# Kubernetes release acceptance

## Scope and environment

Run from the repository root against a local minikube profile. Use the step-by-step operator guide in `docs/KUBERNETES.md`. Use a clean checkout, uv, Podman with a Linux builder, Helm, kubectl, Python 3.12+ and a minikube node matching the selected platform. Check the active context and node architecture before making changes.

Use the existing `minikube` profile and only reserved slots `test-1` through `test-10`. Keep `dev` and `uat` out of test runs. Keep operator and application permissions separate. The operator runs the commands, the bootstrap owner administers the workspace, Alice tests member workflows, and a signed-out browser tests denial. Use new test credentials supplied locally and a fresh reservation per trial. Never use development, UAT or production data. Do not record passwords, cookies, provider keys, signed URLs, raw Secret objects or unredacted environment dumps.

```sh
export PROFILE=minikube
export REL=agentos
export BUILD_ID="$(uuidgen | tr A-Z a-z)"
export REV="$(git rev-parse HEAD)"
export TAG="qa-$(git rev-parse --short=12 HEAD)-$BUILD_ID"
export IMAGE="localhost/agentos:$TAG"
export OUT=dist/kubernetes
export BUNDLE_A="$OUT/$BUILD_ID/a"
export CHART="$BUNDLE_A/agentos-0.1.0.tgz"
export QA=deploy/minikube/qa.sh
minikube -p "$PROFILE" status
kubectl --context "$PROFILE" get nodes -L kubernetes.io/arch
```

The fixture helper must verify the local profile, trial ID and exact slot before setup or cleanup. For every manual Helm or kubectl mutation, first run `sh "$QA" preflight` and stop on failure. Before provisioning, preflight checks the live reservation and planned database against trial state. After provisioning it also checks the actual database identity. For a managed trial it validates the selected TLS and token settings before install. Before a reservation, only namespace provisioning, slot selection, offline rendering and image checks are available. `reserve` writes the assigned slot name to `$OUT/trials/$TRIAL/namespace`. `prepare` provisions an isolated PostgreSQL 16+ instance, a fresh non-public schema in `agentos_test`, a scripted model and tool service, API and bootstrap Secret references, and non-sensitive values files under `$OUT/trials/$TRIAL/`. It must never alter the active kubeconfig context. `status` reports only safe counts, phases, Run IDs, attempt numbers and fixture evidence. Run `sh "$QA" cleanup` after each independent trial to remove only that trial's resources. Check that no owned workloads, hooks, test volumes or schema remain. Retain all namespaces. Keep the release bundle and sanitized evidence.

### Installing a fresh trial

After K8-01, run `sh "$QA" ensure-namespaces` once before the first reservation (see K8-11). Keep `BUILD_ID`, `TAG`, `IMAGE`, `BUNDLE_A` and `CHART` fixed for all trials of A. Repeat the following sequence with a new `TRIAL` for each independent case or fault. Stop at the first unexpected failure. `base.yaml` selects the imported image, ClusterIP, one API replica, one standalone Worker and bootstrap disabled. `seed.yaml` enables the existing bootstrap Secret on first install. For ordinary standalone upgrades and reinstalls use only `base.yaml`. For managed trials keep `managed.yaml` as the last override and use the HTTPS endpoint from K8-08.

The helper's `seed-members` uses the test owner to create Alice and the Architect, Security Reviewer and Perf Reviewer presets. It saves a fixture connection as the workspace default using a disposable key and enables the controlled scripts. It registers the trial's synthetic MCP write tool `record_marker` on Perf Reviewer for K8-07, with an isolated ledger and acknowledgement gate. No real provider receives these writes.

```sh
export TRIAL="$(uuidgen | tr A-Z a-z)"
unset NS
sh "$QA" reserve
export NS="$(cat "$OUT/trials/$TRIAL/namespace")"
sh "$QA" preflight
sh "$QA" prepare
export BASE="$OUT/trials/$TRIAL/base.yaml"
export SEED="$OUT/trials/$TRIAL/seed.yaml"
sh "$QA" preflight
helm upgrade --install "$REL" "$CHART" --kube-context "$PROFILE" -n "$NS" -f "$BASE" -f "$SEED" --wait --timeout 5m
sh "$QA" seed-members
sh "$QA" status
kubectl --context "$PROFILE" -n "$NS" port-forward service/agentos-api 15184:5184
```

Use `http://127.0.0.1:15184` in a browser. Use a distinct available local port for concurrent trials and adjust all URLs accordingly. Run additional commands in another terminal with the same exported variables. Restart port forwarding when the selected API Pod changes. For normal upgrades use the command below with the indicated extra values file or override appended. Preflight runs the upgrade compatibility check against the selected target bundle. Stop on any mismatch. A new terminal must reuse the same trial ID, namespace and build tag. The fixture checks these values before operating.

```sh
sh "$QA" preflight
helm upgrade "$REL" "$CHART" --kube-context "$PROFILE" -n "$NS" -f "$BASE" --wait --timeout 5m
```

## K8-01 — Build, check and import

**Scenarios** “Build and import the release on minikube” and “Detect an unusable release before rollout”.

**Prerequisites** Operator, clean revision, local profile and matching builder. No installed release is needed.

1. For an ARM64 node run the commands below. Substitute `linux/amd64` on AMD64. Place an untracked synthetic file called `.secrets/build-exclusion-probe` containing `IMAGE-EXCLUDE-81` in the disposable checkout before building. Remove only that file afterward.
2. Inspect the packaged manifests, image history and extracted layers using the documented artifact checker. Confirm CLI help lists all three commands, verify package assets and verify a nonzero numeric runtime UID.
3. Before importing, run the node check for an absent test tag. On a separate copy corrupt one byte of the image tar, then try verification. Also try the opposite node architecture in a copy of the release metadata. Keep the original artifacts intact.
4. Import the original archive and verify the node image identity. Use the actual packaged chart for the remaining cases.

```sh
export PLATFORM=linux/arm64
sh scripts/build-release.sh --revision "$REV" --platform "$PLATFORM" --image "$IMAGE" --chart-version 0.1.0 --output-dir "$BUNDLE_A"
(cd "$BUNDLE_A" && shasum -a 256 -c SHA256SUMS)
helm lint deploy/helm/agentos -f deploy/minikube/render.yaml
helm template "$REL" "$CHART" -f deploy/minikube/render.yaml > "$OUT/rendered.yaml"
minikube -p "$PROFILE" image load "$BUNDLE_A/agentos-image.tar"
sh "$QA" check-image "$BUNDLE_A/release.json"
```

**Expected** Each negative check identifies the relevant mismatch before rollout. The original archive verifies and loads locally. The chart, image and manifest agree on generation 1 and supported set `[1]`. No host path, synthetic marker, development environment, working tree or fixture data ships in the image. The chart selects the same image for all roles and grants no Pod-creation rights.

**Evidence** Record revision, builder and node platform, versions, image ID, archive checksums, lint output and failure categories.

## K8-02 — Bootstrap once and retain state

**Scenario** “Initialize an empty workspace and restart it”.

**Prerequisites** Operator, owner and Alice, fresh trial with the original owner login held privately. Keep the two users in separate browser profiles.

1. Inspect the rendered install Job and runtime Pod specifications by key name. Confirm only the install Job references the bootstrap Secret. Open the workspace and verify a single owner and General Agent.
2. Run `sh "$QA" scenario pending`. As Alice submit `@architect Save SHARED-22 in /shared/plan.txt and ask which city.` Wait for the question and record the thread, Agent version and shared file revision.
3. Run `sh "$QA" retire-bootstrap` to remove only the fixture bootstrap Secret. Restart both Deployments using `kubectl --context "$PROFILE" -n "$NS" rollout restart deployment/agentos-api deployment/agentos-worker`. Wait for readiness. Reconnect and sign in as owner with the original password. Verify the owner cannot read Alice's unshared thread. In Alice's profile reopen her thread and answer `Shanghai`.
4. Run the ordinary upgrade without seed values. Inspect the upgrade hook references and run `sh "$QA" status`.

**Expected** The same owner can sign in without gaining access to Alice's thread. Alice sees one question, one answer and the original shared marker. The fixture confirms use of the saved connection after replacement. No duplicate workspace, seed Agent or owner appears. No runtime or upgrade Job receives the initial password.

**Evidence** Save non-secret reference names, before and after Pod IDs, object counts, thread ID, version, file revision and provider receipt count.

## K8-03 — Diagnose configuration failures

**Scenario** “Reject missing or unsafe configuration”.

**Prerequisites** Operator. Use a fresh reservation per fault, complete preparation through the definition of `SEED` and stop before installation. Use only the disposable trial's override files and Secrets. The fixture preflight verifies ownership and the real target even when the failure being exercised needs an intentionally invalid configuration.

1. Run the fresh install command with `--set-string bootstrap.existingSecret=missing-owner` appended. In a separate trial use `empty-password.yaml` to reference an existing Secret with an empty password. Check that the install Job runs `agentos init --bootstrap` with `AGENTOS_DEPLOYMENT_MODE=kubernetes` and reports only the missing `AGENTOS_PASSWORD` field before connecting. In another empty trial omit `-f "$SEED"` entirely. Verify `agentos init --require-ready` fails with no schema, table or marker created.
2. Append `-f "$OUT/trials/$TRIAL/<fault>.yaml"` to the fresh command, one trial per fault. Use `missing-key`, `empty-db`, `empty-key`, `invalid-key`, `db-offline`, `public-schema` and `conflicting-path`. The last case supplies a DSN with `-csearch_path` naming a different disposable schema. Check the failure stage, hook status, ready Pods and claims. Run `sh "$QA" check-startup` to repeat the missing database, invalid key and conflicting path checks with isolated `init --require-ready`, `serve` and `worker` commands. Also try bare `init` and `init --bootstrap --require-ready` in the image. Both must reject the command before database access.
3. Capture `helm history "$REL" --kube-context "$PROFILE" -n "$NS"` if a revision exists. Run `sh "$QA" check-redaction` against rendered resources, history, probe responses, events and logs before cleanup. Do not print the test markers. For a render failure with no release go directly to step 5.
4. For a failed first revision only, confirm no prior successful installation, save sanitized diagnostics and run `sh "$QA" preflight`. Uninstall with `helm uninstall "$REL" --kube-context "$PROFILE" -n "$NS" --wait`. Use `sh "$QA" clean-failed-hooks` to remove only the trial's remaining Jobs. Verify the release is absent and the original database and Secrets remain. Never apply this step to a failed upgrade.
5. Clear the fault and check seed counts using `sh "$QA" status`. Run preflight and repeat the install with the correct base and seed files for an unseeded target. In another trial with both the metrics and model Secrets intentionally absent use `fail-after-seed.yaml` to fail the first release after initialization. Repeat steps 3 and 4, then reinstall with base alone. Confirm owner login and counts in both paths.

**Expected** Each invalid input fails visibly before new workloads serve or claim. No credentials appear in diagnostics, no local default database is used and no conflicting schema is written. After cleanup a fresh install can seed once. A committed seed survives retry without another password or a second owner.

**Evidence** Record hook arguments, failure stage and field name, before and after catalog counts, failed or absent revision, claim count, redaction result, hook cleanup, retry type and post-retry account count.

## K8-04 — Use the live workspace

**Scenario** “Use the workspace through a supported endpoint”.

**Prerequisites** Alice, signed-out browser, fresh trial and operator. For ingress use a test controller with known source IPs, a trusted test certificate and the slot-specific hostname `$NS.agentos.test` mapped to that controller. A real-provider trial also needs an operator-provided test model Secret and a supported browser.

1. Run `sh "$QA" scenario export`. Sign in as Alice and submit `@architect Export a CSV containing North,7.` Open the live trace while the model streams. Download the resulting file and inspect the tool receipt and usage.
2. In the signed-out browser try opening the same thread and download. Run `sh "$QA" check-access` for the unauthenticated WebSocket and HTTP checks. Inspect Services and Ingresses. Confirm the default API trusts only loopback. Run `sh "$QA" check-proxy` to render ingress with absent, malformed, wildcard and all-address proxy lists. In the controlled HTTP and WebSocket harness repeat the same HTTPS-origin requests with a trusted non-loopback proxy and a peer outside the list. Use the same Host, valid test session where required, request guard and forwarded scheme.
3. First confirm the controller watches the reserved namespace and is authorized to read its Ingress and TLS Secret. With a restricted shared controller, a temporary instance watching only this trial may use a separate loopback HTTPS port. Set `ingress.className` to the installed class and `ingress.trustedProxyCIDRs` in the trial's `ingress.yaml` to the controller sources seen by the API. Append `-f "$OUT/trials/$TRIAL/ingress.yaml"` to the ordinary upgrade. Repeat the browser actions from steps 1 and 2 through the slot URL (for example `https://test-1.agentos.test`). Verify login, task submission, secure cookie, public callback origin and authenticated `wss` updates on `/api/events`. If the controller is unavailable, record the live ingress leg as unexecuted.
4. End the fixture trial. Reserve a fresh slot and use `sh "$QA" prepare --real-model` in place of ordinary preparation. Use the new base and seed files with the operator's real endpoint, model and existing Secret reference. Do not start a fixture provider, override `AGENTOS_MODEL_URL` with a scripted endpoint, run `seed-members` or save a workspace connection. Install and port-forward. Verify the clean General Agent uses the inherited provider, then run `uv run python tests/acceptance.py http://127.0.0.1:15184` with `AGENTOS_USER` and `AGENTOS_PASSWORD` supplied privately to the test process. Correlate the READY request with provider and usage evidence. If credentials or connectivity are missing, report that leg separately as unverified.

**Expected** The member sees the live reply and downloads the expected row. Unauthenticated access discloses no thread or stream. No Worker Service is exposed. Unsafe ingress values fail rendering. The trusted proxy permits login, task creation and an authenticated stream. The untrusted peer cannot supply the HTTPS scheme and gets HTTP 403 and a rejected WebSocket handshake. The real trial records a real model call for READY with zero tool calls.

**Evidence** Save service types, proxy test results, response codes, CSV checksum, authenticated frame count, safe receipt metadata and actual provider status.

## K8-05 — Scale and preserve stage barriers

**Scenario** “Scale Workers while the API continues serving”.

**Prerequisites** Operator and Alice. Fresh standalone trial with one Worker. Use a second terminal to observe the API Pod UID, Worker Pod names and platform heartbeats.

1. Upgrade with `--set worker.replicas=2`. Wait for two distinct ready instances. Run `sh "$QA" scenario parallel` to delay both first-stage calls by five seconds.
2. Send `@security-reviewer @perf-reviewer Review billing in parallel, then @architect summarize.` Inspect the execution log and run `sh "$QA" status` while both are active. Reload history during execution.
3. After the summary, upgrade with `--set worker.replicas=0`. Send `@architect Reply SCALE-81.` Confirm the queued state, then repeat the ordinary upgrade with one replica.

**Expected** Two different Workers overlap. Architect runs once after both replies. At zero Workers, history remains readable and work stays queued. One reply appears after scale-up. The API Pod UID stays unchanged.

**Evidence** Record Worker instances, stage times, API UID, queued Run ID and reply counts.

## K8-06 — Exercise health signals

**Scenario** “Distinguish a dependency outage from a stalled process”.

**Prerequisites** Operator and Alice. Use a disposable fixture database with no unrelated clients. Run steps 1–3 once with a standalone Worker and again in a new trial configured for managed TLS as in K8-08 steps 1 and 2. Record the probe thresholds, Pod UIDs, initial restart counts (zero) and fixture call counts. Open an authenticated `/api/events` connection and keep the workspace open.

1. Run `sh "$QA" scenario slow` and submit `@architect Reply HEALTH-93 after the delay.` Keep the model waiting longer than a liveness failure window and observe probes through `sh "$QA" status`. Release with `sh "$QA" release`.
2. After completion, confirm the socket is connected and run `sh "$QA" db-offline` to suspend only the fixture database with connections still open. Observe API and Worker readiness, loop progress, eligibility and restart counts for more than two full liveness failure windows. Use the operator's Pod and fixture status even when the Service has no ready endpoint. Always run `sh "$QA" db-online` to resume the owned fixture, including after a failed assertion.
3. Wait for readiness and managed eligibility to return without restarting Pods. Verify the authenticated stream resumes or reconnects, submit `@architect Reply ONLINE-94.` and confirm a single live reply.
4. In managed mode keep the database online and run `sh "$QA" check-managed-outage`. The helper drains `qa-b` and waits until it cannot claim. Through the trial HTTPS gate, exercise both 500 and 503 separately for registration and heartbeat on `qa-a`. For registration, arm the fault before deliberate replacement. For heartbeat, start with an eligible instance. For each fault the helper waits for the error and loss of eligibility, then submits `@architect Reply GATE-95.` as Alice in a new thread. Check the helper report for the observed response, a queued Run, zero claims and live loop ticks before release. It clears each fault and waits for the same instance to regain eligibility and complete its Run once. It restores the pool and clears outstanding faults on exit.
5. In the standalone trial after recovery run `sh "$QA" stall-worker` on the idle instance. The standalone fixture sends its test entry point SIGUSR1 to block the main thread beyond the liveness threshold and leaves the probe executable runnable. Wait for recovery and submit `@architect Reply RECOVERED.`

**Expected** The long request completes. During database suspension all affected Pods report `Ready=False` with unchanged UIDs and `restartCount=0`. Probes make no model calls or workspace changes. Recovery restores readiness, streams and task processing. Each managed API failure pauses claims without a crash. Distinguish planned registration replacements from container restarts. Only the deliberate loop stall triggers a restart. Old status files cannot make its replacement ready.

**Evidence** Record outage duration, readiness and eligibility transitions, UIDs, restart counts, instance changes, frame and request counts and response codes.

## K8-07 — Compare graceful and abrupt replacement

**Scenarios** “Drain a Worker with an active task” and “Recover a lost Worker from a checkpoint”.

**Prerequisites** Operator and Alice, one standalone Worker, fresh trial for each fault. Set the grace interval to 60 seconds for the drain trial. Use only the local synthetic tool provider.

1. Select `sh "$QA" scenario drain` and submit `@architect Finish DRAIN-41.` When the Worker is active, queue `@architect Reply NEXT-42.` in a separate thread. Run `sh "$QA" terminate-worker` to request graceful deletion. Release the fixture within ten seconds.
2. In a fresh trial run `sh "$QA" scenario checkpoint`. Submit `@architect Save CHECK-71 to /shared/receipt.txt and confirm.` Wait for the durable effect and a held next model call. Run `sh "$QA" interrupt-worker` to terminate the selected test process abruptly via the fixture-only SIGUSR2 handler. The recovery gate lasts 165 seconds, covering the 120-second lease. Wait for lease recovery, then release the delayed call.
3. Repeat step 2 using `sh "$QA" scenario unknown-write` and `@perf-reviewer Record marker WRITE-99.` Interrupt after the mock provider accepts the write and before acknowledgement. Inspect the intervention status, provider ledger and rerun control.

**Expected** The draining instance finishes DRAIN-41 and never claims NEXT-42. A different instance resumes CHECK-71 with the original Run ID and a later attempt. One confirmed file effect and one terminal answer survive. WRITE-99 is recorded once, remains uncertain in AgentOS and cannot be replayed automatically.

**Evidence** Record drain time, attempt numbers, Worker IDs, revision and effect counts, error code and final message count. Exclude lease tokens.

## K8-08 — Replace a managed Worker

**Scenario** “Replace a managed plugin Worker”.

**Prerequisites** Owner, operator and Alice. Prepare a clean trial without installing or enabling ingress. Use `sh "$QA" prepare --managed` instead of ordinary preparation. The fixture supplies a temporary CA, an API TLS Secret for `agentos-api.$NS.svc` and `127.0.0.1`, a separate `qa-gate.$NS.svc` certificate and trial HTTPS Service, a Worker CA mount, two ID-specific token Secrets, the matching API JSON Secret and a trusted test wheel with read-only `qa_echo`. Trust the test CA only in the trial clients. Use `https://127.0.0.1:15184` for the forwarded API throughout.

1. Run `sh "$QA" check-managed-config` against `managed.yaml` with each fixture override in turn. Render the default direct API target and the trial's `managed.apiServiceName=qa-gate` override. Reject `duplicate-worker.yaml`, `cleartext-api.yaml`, `missing-tls.yaml`, `ip-api.yaml`, `wildcard-api.yaml`, `external-api.yaml` and `other-namespace-api.yaml`. Run token preflight on `mismatched-token.yaml`. Verify each negative result before installing. Restore the original inputs.
2. Append `-f "$OUT/trials/$TRIAL/managed.yaml"` to the fresh install command, after running managed preflight. Complete member seeding and port forwarding. Confirm `AGENTOS_PLUGIN_ADMIN` names `owner`, registered IDs are `qa-a` and `qa-b`, each has a private directory and only its own token, and there is no standalone pool. Run `sh "$QA" check-managed-tls` to verify the Worker connects to `https://qa-gate.$NS.svc:5184`, the gate verifies `https://agentos-api.$NS.svc:5184`, each leg rejects a wrong CA or name and the model client retains its public roots. Confirm the API Service still selects only API Pods.
3. Confirm Alice lacks upload access. As owner upload the wheel, wait for both targets and publication, then enable `qa_echo` on a disposable Agent. Drain `qa-b` with `sh "$QA" drain-managed qa-b`. Run `sh "$QA" hold-plugin qa-a` and `sh "$QA" replace-managed qa-a`. Wait for `sh "$QA" status` to show a new instance with an empty cache and the wheel GET held at the trial gate. During the 60-second hold submit `Use qa_echo with PLUGIN-33.` as Alice on the disposable Agent. Confirm the Run stays queued through two successful heartbeats while `qa-a` remains live and ineligible.
4. Run `sh "$QA" release` before the download deadline, including on assertion failure. Verify the held download resumes, the replacement becomes eligible after loading and the original queued Run completes once. Treat an expired gate or a missing hold observation as a failed test. Do not resubmit.

**Expected** Invalid values and mismatched token maps fail before rollout. Without ingress, the configured plugin administrator can upload over TLS and Alice cannot. The replacement verifies the internal endpoint, loads the wheel and completes the request under its own identity. The tool returns PLUGIN-33. Secrets remain outside traces.

**Evidence** Capture validation outcomes, certificate and public root checks, gate counts, heartbeat and claim times, safe identity labels, authorization results, wheel digest, instance transitions, eligibility and one receipt.

## K8-09 — Upgrade, roll back and reinstall

**Scenarios** “Upgrade and roll back compatible revisions” and “Reinstall after uninstall”.

**Prerequisites** Operator, owner and Alice. Install A as in K8-02. Keep a backup of the trial schema and the operator's credential key separately. Build B into its own directory from a clean compatible revision using the K8-01 platform. The two bundles must each have a unique image tag and chart version. Keep A's environment unchanged.

```sh
export BUNDLE_B="$OUT/$BUILD_ID/b"
export IMAGE_B="localhost/agentos:$TAG-b"
sh scripts/build-release.sh --revision "$REV" --platform "$PLATFORM" --image "$IMAGE_B" --chart-version 0.1.1 --output-dir "$BUNDLE_B"
(cd "$BUNDLE_A" && shasum -a 256 -c SHA256SUMS)
(cd "$BUNDLE_B" && shasum -a 256 -c SHA256SUMS)
minikube -p "$PROFILE" image load "$BUNDLE_B/agentos-image.tar"
sh "$QA" check-image "$BUNDLE_B/release.json"
```

1. As Alice create the K8-02 pending question under A and leave it unanswered. Retire the fixture bootstrap Secret. As owner verify the original login independently. Run `helm history "$REL" --kube-context "$PROFILE" -n "$NS"` and set `REVISION_A` to the installed numeric revision. Record its image, schema marker and stored rollback hook.
2. Run `sh "$QA" check-upgrade "$BUNDLE_B/release.json"`. This verifies the pair against the live schema and prepares the non-secret image override `$OUT/trials/$TRIAL/b.yaml`. Run `sh "$QA" preflight` using the selected B target, then `helm upgrade "$REL" "$BUNDLE_B/agentos-0.1.1.tgz" --kube-context "$PROFILE" -n "$NS" -f "$BASE" -f "$OUT/trials/$TRIAL/b.yaml" --wait --timeout 5m`. Confirm B's image and generation. As Alice open the same thread without answering.
3. Run `sh "$QA" check-incompatible "$BUNDLE_A/release.json" "$BUNDLE_B/release.json"`. Use separate targets in `agentos_test` for an absent schema, unmarked tables, `initializing` markers of both origins and unsupported generation 2. For each, run upgrade and rollback preflight. Execute the rendered retained install and upgrade Jobs (`--require-ready`) and stored rollback Job (`--check-only`) separately. Confirm none receives a bootstrap Secret or changes the catalog, marker or row counts, even with reused seed values on upgrade. Verify isolated API and Worker startup also stops before schema changes, serving or claiming. Record the unchanged live revision and Pod UIDs. Never edit the running workspace's marker.
4. Run `sh "$QA" check-rollback "$BUNDLE_A/release.json" "$REVISION_A"` against the original database. Only after success and preflight run `helm rollback "$REL" "$REVISION_A" --kube-context "$PROFILE" -n "$NS" --wait --timeout 5m`. Verify the read-only hook succeeded without the bootstrap Secret. Reconnect, verify owner login, then as Alice answer `Singapore` once and check saved model access.
5. After preflight run `helm uninstall "$REL" --kube-context "$PROFILE" -n "$NS" --wait`. Inspect the namespace, hooks, database and Secret names. Repeat the install command for A using only base values. Skip member seeding. Check owner login and have Alice reopen her original thread. Verify both directories against their checksums again.
6. Run `sh "$QA" check-import` using the release image and a stopped synthetic SQLite workspace with a custom owner, encrypted connection and matching key. Use a separate empty trial schema. Exercise the sequence failure and retry checks in `tests/test_postgresql_storage.py` against disposable schemas. Verify a failed first import cannot pass `--require-ready` or resume as `--bootstrap` even with valid test inputs. Check that the import retry commits the workspace and `ready` marker together. In the isolated check Pod, `deploy/minikube/isolated.py` runs `agentos import-sqlite` twice against the same temporary `workspace.sqlite3` and valid target. Confirm both invocations succeed. Check a single ready generation, unchanged counts on repeat and no default seed. Start isolated API and Worker processes in deployment mode without a bootstrap Secret and verify the imported login and a fixture task.

**Expected** Unsupported generations fail before workload replacement. Same-generation B upgrades and rolls back to A successfully. Alice's thread accepts exactly one answer. Uninstall preserves dependencies and reinstall retains the same owner, members, connection and history.

**Evidence** Save both manifest identities, checksum results, revision numbers, image identifiers, generation and compatibility decisions, hook arguments and results, import rollback and retry outcomes, account counts and response counts. Do not include backup contents.

## K8-10 — Check gVisor separately

**Scenario** “Check the runtime without enabling Agent sandboxes”.

**Prerequisites** Operator. Keep a normal application release running. In another terminal reserve a different test slot with a fresh trial ID. No application credentials are needed in that slot.

1. Run `kubectl --context "$PROFILE" get runtimeclass` and inspect the intended class and handler. Run `sh "$QA" check-runtime gvisor`. The helper creates a temporary Pod only when the requested class exists, runs a fixed harmless marker command, captures runtime evidence and cleans up on every exit path.
2. Repeat with `sh "$QA" check-runtime qa-no-such-class` and the fixture's `--simulate-start-failure` flag in separate trials. Confirm the original API and Worker Pod templates and identities are unchanged. Release the empty test slot.

**Expected** Successful execution requires the intended handler and marker, with no default-runtime fallback. An absent class reports a skip and a failed start reports failure. No test Pod remains. The normal application remains usable in all three paths.

**Evidence** Record runtime class, handler, status, sanitized event reason, marker and cleanup result separately from the application verdict.

## K8-11 — Reserve namespaces safely

**Scenarios** “Allocate two test environments concurrently” and “Protect long-lived environments and neighboring trials”.

**Prerequisites** Local operator, context `minikube`, two independent terminals with unique trial IDs and local state directories. Run the create-only namespace command once before the other cluster cases. Simulate negative operations with the fixture's preflight mode. Never run a destructive test against an occupied slot or a persistent environment.

1. Run `sh "$QA" ensure-namespaces` twice. List `test-1` through `test-10`, `dev` and `uat` with `kubectl --context "$PROFILE" get namespaces`. Compare UIDs. Render the environment overlays offline and inspect only their target names, database names and Secret references.
2. Select a free slot, for example `test-1`. In both terminals concurrently run `sh "$QA" reserve test-1`. Confirm one winner. In the other terminal run `sh "$QA" reserve` with no slot. Prepare both trials. Record distinct namespaces, reservation UIDs and schema names.
3. Use `sh "$QA" check-reservations --simulate-full` to model ten occupied slots without acquiring other users' slots. Use the same preflight harness to try `dev`, `uat`, `test-11`, another context, a DSN for `agentos_dev` and a stale reservation UID. No cluster writes are permitted during these probes.
4. From the first terminal attempt cleanup preflight against the second reservation. Then run ordinary cleanup of the first trial. Check that the second fixture is still healthy and that all namespaces retain their original UIDs. Release the second trial and confirm both reservations are gone.

**Expected** Namespace setup is idempotent. Shared test resources never cross trials. Collisions, exhausted capacity, foreign ownership and unsafe targets return clear errors. The test pool never spills into another environment. Each trial removes only its own resources and releases its slot last.

**Evidence** Record namespace names, reservation outcomes, unique schema names, rejection categories and retained UIDs. Keep all credential values private.

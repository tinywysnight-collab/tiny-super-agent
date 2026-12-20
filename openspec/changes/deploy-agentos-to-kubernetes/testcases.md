# Kubernetes release acceptance

## Scope and environment

Run from the repository root against a local minikube profile. These commands define the interface to be delivered with the change. The step-by-step operator guide will live at `docs/KUBERNETES.md`. Use a clean checkout, uv, Podman with a Linux builder, Helm, kubectl, Python 3.12+ and a minikube node matching the selected platform. Check the active context and node architecture before making changes.

Use the existing `minikube` profile and only reserved slots `test-1` through `test-10`. Keep `dev` and `uat` out of test runs. Keep operator and application permissions separate. The operator runs the commands, the bootstrap owner administers the workspace, Alice tests member workflows, and a signed-out browser tests denial. Use new test credentials supplied locally and a fresh reservation per trial. Never use development, UAT or production data. Do not record passwords, cookies, provider keys, signed URLs, raw Secret objects or unredacted environment dumps.

```sh
export PROFILE=minikube
export REL=agentos
export TRIAL="$(uuidgen | tr A-Z a-z)"
export REV="$(git rev-parse HEAD)"
export TAG="qa-$(git rev-parse --short=12 HEAD)-$TRIAL"
export IMAGE="localhost/agentos:$TAG"
export OUT=dist/kubernetes
export CHART="$OUT/agentos-0.1.0.tgz"
export QA=deploy/minikube/qa.sh
minikube -p "$PROFILE" status
kubectl --context "$PROFILE" get nodes -L kubernetes.io/arch
```

The fixture helper must verify the local profile, trial ID and exact slot before setup or cleanup. For every manual Helm or kubectl mutation, first run `sh "$QA" preflight` and stop on failure. The preflight checks the live reservation and selected database against trial state. Before a reservation, only namespace provisioning, slot selection, offline rendering and image checks are available. `reserve` writes the assigned slot name to `$OUT/trials/$TRIAL/namespace`. `prepare` provisions an isolated PostgreSQL 16+ instance, a fresh non-public schema in `agentos_test`, a scripted model and tool service, API and bootstrap Secret references, and non-sensitive values files under `$OUT/trials/$TRIAL/`. It must never alter the active kubeconfig context. `status` reports only safe counts, phases, Run IDs, attempt numbers and fixture evidence. Run `sh "$QA" cleanup` after each independent trial to remove only that trial's resources. Check that no owned workloads, hooks, test volumes or schema remain. Retain all namespaces. Keep the release bundle and sanitized evidence.

### Installing a fresh trial

After K8-01 and the namespace setup in K8-11, generate a new `TRIAL` and repeat this sequence for each case unless directed otherwise. `base.yaml` selects the imported image, ClusterIP, one API replica, one standalone Worker and bootstrap disabled. `seed.yaml` enables the existing bootstrap Secret on first install. Use only `base.yaml` for ordinary upgrades and reinstalls. The helper's `seed-members` uses the test owner to create Alice and the Architect, Security Reviewer and Perf Reviewer presets. It saves a fixture connection through the application using a disposable key and activates the controlled scripts below.

```sh
sh "$QA" reserve
export NS="$(cat "$OUT/trials/$TRIAL/namespace")"
sh "$QA" preflight
sh "$QA" prepare
export BASE="$OUT/trials/$TRIAL/base.yaml"
export SEED="$OUT/trials/$TRIAL/seed.yaml"
helm upgrade --install "$REL" "$CHART" --kube-context "$PROFILE" -n "$NS" -f "$BASE" -f "$SEED" --wait --timeout 5m
sh "$QA" seed-members
sh "$QA" status
kubectl --context "$PROFILE" -n "$NS" port-forward service/agentos-api 15184:5184
```

Use `http://127.0.0.1:15184` in a browser. Use a distinct available local port for concurrent trials and adjust all URLs accordingly. Run additional commands in another terminal with the same exported variables. Restart port forwarding when the selected API Pod changes. For normal upgrades use the command below with the indicated extra values file or override appended. A new terminal must reuse the same trial ID, namespace and build tag. The fixture checks these values before operating.

```sh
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
sh scripts/build-release.sh --revision "$REV" --platform linux/arm64 --image "$IMAGE" --chart-version 0.1.0
(cd "$OUT" && shasum -a 256 -c SHA256SUMS)
helm lint deploy/helm/agentos -f deploy/minikube/render.yaml
helm template "$REL" "$CHART" -f deploy/minikube/render.yaml > "$OUT/rendered.yaml"
minikube -p "$PROFILE" image load "$OUT/agentos-image.tar"
sh "$QA" check-image
```

**Expected** Each negative check identifies the relevant mismatch before rollout. The original archive verifies and loads locally. No host path, synthetic marker, development environment, working tree or fixture data ships in the image. The chart selects the same image for all roles and grants no Pod-creation rights.

**Evidence** Record revision, builder and node platform, versions, image ID, archive checksums, lint output and failure categories.

## K8-02 — Bootstrap once and retain state

**Scenario** “Initialize an empty workspace and restart it”.

**Prerequisites** Operator and owner, fresh trial with the original owner login held privately.

1. Inspect the rendered install Job and runtime Pod specifications by key name. Confirm only the install Job references the bootstrap Secret. Open the workspace and verify a single owner and General Agent.
2. Run `sh "$QA" scenario pending`. As Alice submit `@architect Save SHARED-22 in /shared/plan.txt and ask which city.` Wait for the question and record the thread, Agent version and shared file revision.
3. Run `sh "$QA" retire-bootstrap` to remove only the fixture bootstrap Secret. Restart both Deployments using `kubectl --context "$PROFILE" -n "$NS" rollout restart deployment/agentos-api deployment/agentos-worker`. Wait for readiness. Reconnect, sign in with the original password and answer `Shanghai`.
4. Run the ordinary upgrade without seed values. Inspect the upgrade hook references and run `sh "$QA" status`.

**Expected** The same owner can sign in. Alice sees one question, one answer and the original shared marker. The fixture confirms use of the saved connection after replacement. No duplicate workspace, seed Agent or owner appears. No runtime or upgrade Job receives the initial password.

**Evidence** Save non-secret reference names, before and after Pod IDs, object counts, thread ID, version, file revision and provider receipt count.

## K8-03 — Diagnose configuration failures

**Scenario** “Reject missing or unsafe configuration”.

**Prerequisites** Operator. Run `reserve` and `prepare` without installing in a fresh slot for each fault. Use the install command with the fault override applied last.

1. Try `--set-string bootstrap.existingSecret=missing-owner` with bootstrap enabled. Then try a fresh empty database with bootstrap disabled.
2. Repeat with the fixture overrides `missing-key.yaml`, `db-offline.yaml` and `public-schema.yaml` from the trial directory, one per trial. Observe the error, hook status and counts of ready application replicas and task claims.
3. Use `sh "$QA" check-redaction` to compare synthetic markers with rendered resources, Helm history, logs and responses without printing actual values. Retry with the original valid install values after clearing the fault.

**Expected** Each invalid installation fails or times out within its documented bound. The affected revision accepts no work. The checked surfaces contain no credentials. A valid retry initializes the intended schema once.

**Evidence** Record the failure stage, sanitized reason, zero claims, redaction result and post-retry account count.

## K8-04 — Use the live workspace

**Scenario** “Use the workspace through a supported endpoint”.

**Prerequisites** Alice, signed-out browser, fresh trial and operator. For ingress use a test controller, trusted test certificate and the slot-specific hostname `$NS.agentos.test` mapped to that controller.

1. Run `sh "$QA" scenario export`. Sign in as Alice and submit `@architect Export a CSV containing North,7.` Open the live trace while the model streams. Download the resulting file and inspect the tool receipt and usage.
2. In the signed-out browser try opening the same thread and download. Run `sh "$QA" check-access` for the unauthenticated WebSocket and HTTP probes. Inspect Services and Ingresses.
3. Repeat through the slot-specific URL (for example `https://test-1.agentos.test`) using the trial's `ingress.yaml` upgrade override. Check the secure cookie attribute, public callback origin and authenticated WebSocket. If ingress infrastructure is unavailable record this leg as unexecuted.
4. In a separate fresh trial using an operator-provided test model Secret, run `uv run python tests/acceptance.py http://127.0.0.1:15184` with the owner login supplied privately. Keep fixtures and real provider results separate.

**Expected** The member sees the live reply and downloads the expected row. Unauthenticated access discloses no thread or stream. No Worker Service is exposed. The real trial records model usage for READY with zero tool calls.

**Evidence** Save service types, response codes, CSV checksum, authenticated frame count, safe receipt metadata and actual provider status.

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

**Prerequisites** Operator with an isolated fixture database and one Worker. Confirm no other client uses that database. Record initial restart and fixture call counts.

1. Run `sh "$QA" scenario slow` and submit `@architect Reply HEALTH-93 after the delay.` Keep the model waiting longer than the liveness interval and observe probes through `sh "$QA" status`. Release with `sh "$QA" release`.
2. After completion run `sh "$QA" db-offline` to suspend only the disposable fixture database. Observe readiness and liveness for two full failure windows. Run `sh "$QA" db-online` even if an assertion fails.
3. Once ready, run `sh "$QA" stall-worker` on the idle instance. The fixture suspends its main process beyond the configured liveness threshold and leaves the probe executable runnable. Wait for recovery and submit `@architect Reply RECOVERED.`

**Expected** A responsive Worker survives the long request. The outage removes readiness without a probe-driven restart loop or extra model requests. The stalled process is replaced and stale health data cannot mark the replacement ready. The final task succeeds.

**Evidence** Record status transitions, restart counts, instance changes, response codes and request counts.

## K8-07 — Compare graceful and abrupt replacement

**Scenarios** “Drain a Worker with an active task” and “Recover a lost Worker from a checkpoint”.

**Prerequisites** Operator and Alice, one standalone Worker, fresh trial for each fault. Set the grace interval to 60 seconds for the drain trial. Use only the local synthetic tool provider.

1. Select `sh "$QA" scenario drain` and submit `@architect Finish DRAIN-41.` When the Worker is active, queue `@architect Reply NEXT-42.` in a separate thread. Run `sh "$QA" terminate-worker` to request graceful deletion. Release the fixture within ten seconds.
2. In a fresh trial run `sh "$QA" scenario checkpoint`. Submit `@architect Save CHECK-71 to /shared/receipt.txt and confirm.` Wait for the durable effect and a held next model call. Run `sh "$QA" interrupt-worker` to terminate the selected test process abruptly. Wait for lease recovery, then release the delayed call.
3. Repeat step 2 using `sh "$QA" scenario unknown-write` and `@perf-reviewer Record marker WRITE-99.` Interrupt after the mock provider accepts the write and before acknowledgement. Inspect the intervention status, provider ledger and rerun control.

**Expected** The draining instance finishes DRAIN-41 and never claims NEXT-42. A different instance resumes CHECK-71 with the original Run ID and a later attempt. One confirmed file effect and one terminal answer survive. WRITE-99 is recorded once, remains uncertain in AgentOS and cannot be replayed automatically.

**Evidence** Record drain time, attempt numbers, Worker IDs, revision and effect counts, error code and final message count. Exclude lease tokens.

## K8-08 — Replace a managed Worker

**Scenario** “Replace a managed plugin Worker”.

**Prerequisites** Owner, operator and Alice. Use the trial's `managed.yaml` with an authenticated internal TLS endpoint, trusted test CA and distinct IDs `qa-a` and `qa-b`. The fixture supplies a trusted synthetic wheel with the read-only `qa_echo` operation.

1. Render `duplicate-worker.yaml` as an extra override. Check the validation error. Apply the valid managed values. Confirm two registered IDs, independent writable directories and no standalone pool.
2. As owner publish the wheel and enable `qa_echo` on a disposable Agent. Run `sh "$QA" hold-plugin qa-a` and `sh "$QA" replace-managed qa-a`. Check that the new instance starts with an empty cache and cannot claim work while it is synchronizing.
3. Release the hold, wait for eligibility, then use `sh "$QA" drain-managed qa-b` to leave only the replacement eligible. Ask the disposable Agent `Use qa_echo with PLUGIN-33.`

**Expected** The duplicate configuration cannot be installed. The replacement obtains the published wheel and completes the request under its own identity. The tool returns PLUGIN-33. Secrets remain outside the trace.

**Evidence** Capture safe identity labels, wheel digest, instance transitions, eligibility and one receipt.

## K8-09 — Upgrade, roll back and reinstall

**Scenarios** “Upgrade and roll back compatible revisions” and “Reinstall after uninstall”.

**Prerequisites** Operator, owner and Alice. A fresh installation of bundle A and an independently identifiable compatible bundle B from a second clean build. Import both images. Retain A, both checksums, an isolated database backup and both versions' non-secret overrides.

1. Start the K8-02 pending question under A. Retire the fixture bootstrap Secret. Record the installed revision with `helm history "$REL" --kube-context "$PROFILE" -n "$NS"`.
2. Check compatibility using `sh "$QA" check-upgrade` with the B manifest selected by the fixture. Upgrade using B's chart and image values without bootstrap. Confirm B's image identifiers, open the same thread and leave the question unanswered.
3. Run `sh "$QA" check-rollback unknown` to simulate an unrecognized schema pair. Verify the active revision has not changed. Run `sh "$QA" check-rollback previous` for the compatible pair. Only after success run `helm rollback "$REL" "$REVISION_A" --kube-context "$PROFILE" -n "$NS" --wait --timeout 5m`, substituting the numeric revision from step 1. Answer `Singapore` and verify the saved connection.
4. Run `helm uninstall "$REL" --kube-context "$PROFILE" -n "$NS" --wait`. Inspect the namespace, hooks, database and Secret names. Repeat the install command for A using only base values. Skip member seeding. Sign in again and open the original thread.

**Expected** Unknown compatibility stops rollback before mutation. The compatible path restores A and accepts exactly one answer. Uninstall removes the release without deleting retained dependencies. The same owner, members, connection and thread are present after reinstall.

**Evidence** Save revision numbers, image identifiers, compatibility decisions, schema identity, account counts and response counts. Do not include backup contents.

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

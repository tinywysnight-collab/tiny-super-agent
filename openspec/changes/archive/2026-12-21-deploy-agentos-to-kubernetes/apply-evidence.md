# Apply evidence for deploy-agentos-to-kubernetes

Recorded on 2026-12-20 in the codex/deploy-agentos-to-kubernetes worktree. The three-round specification cycle ended with both final signatures, zero outstanding issues and pass on planning snapshot `e6812aaad4525957a07a8215d395e7e277dd722e0dd1317409965534b3b51630`. The Fix schedule was removed before starting Apply. The active change remains open. This is a partial execution record for the [casebook](testcases.md).

## Local builds

Podman 6.2.1 built both linux/arm64 images from base digest `sha256:424829d39445ded40211563e5d53fa5d492660fd3921e8e6deeb5202e78069ba`. Both builds recorded commit `3c87386b3172c2e26aa8ccdc3064d0c2931b5eb2` plus uncommitted source digest `5e26026274d9f261e76646efd67b888f8799eaa2c19a1670bae116a75826b6f0`. The included worktree inputs matched the packaged digest after installation. These local snapshot builds are ineligible for promotion. The archives, packaged Helm charts, manifests and checksums remain in the ignored build directory `dist/kubernetes/trial-20261220-2135/`. No image or chart was published.

| Field | A | B |
| --- | --- | --- |
| Directory | a | b |
| Tag under localhost/agentos | qa-3c87386-2135 | qa-3c87386-2135-b |
| Image configuration ID | `0ede61f4bc27aedf2b50b2fe17d6150b79359ac25cf82addf27f3f963692ada9` | `6f7707a4d9e06d1aed04951ee2f60dc154614afec7f15172070c066d9bf0ba3b` |
| Helm chart | 0.1.0 | 0.1.1 |
| Image tar SHA-256 | `66e86a9a3b03efcee8b16a0c2558458f61947cc0824096eea2f48193677edeb3` | `b3dac429132104625d74e6f254ec58ceb48563857649bb53bfe68c08ecc26311` |
| Chart SHA-256 | `43136e05f37449c1294032e524709e0e5d699b072308eb2949163e8e7049c6c1` | `e75adba632b684d907ee77d20e07fe91aba6e555345f9baee6cec26c6800ecbc` |
| Manifest SHA-256 | `5a4c891122d62043adddd4535a0ecaf6cb68f322743d35797b76e3d0c27c7b4f` | `194b78e2e32746d60825c1478a677c7bf6060c1170e62f12bb67fc01ed9f455f` |

## Case execution

| Case | Evidence and gaps |
| --- | --- |
| K8-01 | Passed both bundle checksums, CLI and non-root image smoke checks, layer inspection, chart lint and rendering, configuration IDs on the minikube node and generation 1 with supported set [1]. Missing B was rejected before import. An altered tar copy and an opposite-architecture check were rejected. The clean-checkout promotion build remains outstanding. |
| K8-02 | Installed A with explicit bootstrap. One workspace, one owner and General Agent observed. Stored pre-install referenced qa-bootstrap. Runtime Pods and the stored read-only rollback hook omitted it. The owner received 404 for Alice's waiting thread in a separate local fixture. Cluster restart and pending-answer continuity remain open. |
| K8-03 | Startup checks for the three roles rejected malformed configuration before settings. A local isolated CLI drill rejected absent, unmarked, incomplete and generation 2 targets without catalog changes. Upgrade rendering with seed values contained only retained and read-only modes. Failed Helm first-install cleanup and retry remain open. |
| K8-04 | A fresh test-1 trial used no fixture and no saved workspace model connection. The real browser acceptance passed via loopback. Run `589d67cf47e14069b68c65bb9c1d709c` completed once with READY, glm-5.4, 5,504 input tokens, 3 output tokens, one model call and zero tool calls. API and Worker health and UI HTTP 200 were confirmed. A separate PostgreSQL fixture verified Alice's CSV, owner and signed-out denial, HTTP proxy trust and WebSocket origins. Live ingress and the cluster fixture journey remain open. |
| K8-05 | Replica and template checks passed. Live zero, two-Worker overlap and barrier checks remain open. |
| K8-06 | Automated coverage includes blocked readiness, transient heartbeat and both WebSocket samplers, registration retry, 500 and 503 heartbeat recovery, transport loss and revocation. The two database suspensions, slow call, managed fault drill and forced loop stall remain open. |
| K8-07 | Existing queue and checkpoint tests ran. The in-cluster drain, abrupt replacement, and uncertain write ledger drill remain open. |
| K8-08 | Managed chart and negative settings checks passed. The local fixture refreshed its synthetic MCP catalog over loopback and bound record_marker only to Perf Reviewer. The test wheel installed and returned PLUGIN-33 through WorkerPlugins. Two-leg live TLS, managed registration, plugin authorization and replacement delivery remain open. |
| K8-09 | Both images imported with independent IDs. Isolated host CLI checks covered incompatible states and repeated SQLite import. A separate test interrupted sequence handling and retried import. Live upgrade, stored-hook rollback execution, uninstall and retained reinstall remain open. |
| K8-10 | Independent runtime check completed with a failure. The node declared gvisor with handler runsc. FailedCreatePodSandBox reported an exec format error for /usr/bin/containerd-shim-runsc-v1. No marker ran. The missing class returned skip and the simulated failure also stopped at the shim. All three temporary reservations and Pods in test-2 were released. The API and Worker UIDs and restart counts remained unchanged. |
| K8-11 | Two create-only setup runs retained all 12 namespace UIDs. Controlled reservation contention, exhaustion, wrong context, database, namespace and stale UID tests passed. The real pool subsequently rejected another reservation when all slots contained unrelated bindings. No two-trial live database provisioning was attempted after that rejection. |

## Environment and resumption

The existing minikube profile is running Helm release agentos, revision 1, in test-1. API, standalone Worker and dedicated PostgreSQL all remained ready with zero restarts at the 15-minute check. The database is agentos_test, with a ready generation 1 bootstrap marker. No changes were made to dev or uat. The trial uses ClusterIP only. The [operator guide](../../../../docs/KUBERNETES.md) explains login, recovery and cleanup.

A separate cluster operation added the agentos-traefik-reader RoleBinding to every slot at 13:44:49 UTC, after application installation and runtime checks. The fixture allocator rejected the second reservation. The remaining live exercises require an available independent test slot. Preserve the application and existing cluster resources. No verification pass, published casebook or archive has been declared.

Run the following from this worktree to restore the trial settings and inspect status. Restart forwarding only when the existing port is no longer active.

```sh
export PATH="$PWD/dist/kubernetes/tools/darwin-arm64:$PWD/.venv/bin:$PATH"
export PROFILE=minikube NS=test-1 REL=agentos OUT=dist/kubernetes QA=deploy/minikube/qa.sh
export TRIAL=21e66be4-993a-42b6-a0b0-6f7bfb507c5a
export BUILD_ID=trial-20261220-2135 TAG=qa-3c87386-2135
export BUNDLE_A="$OUT/$BUILD_ID/a" BUNDLE_B="$OUT/$BUILD_ID/b" IMAGE="localhost/agentos:$TAG"
export BASE="$OUT/trials/$TRIAL/base.yaml" CHART="$BUNDLE_A/agentos-0.1.0.tgz"
sh "$QA" preflight && sh "$QA" status
kubectl --context minikube -n test-1 port-forward --address 127.0.0.1 service/agentos-api 15184:5184
```

Keep the reservation while the app is in use. Only after retiring this trial, run `sh "$QA" cleanup` with these settings. That operation discards the isolated database and trial Secrets. The namespace remains.

## Repository checks

The final run passed locked uv synchronization, Ruff on src and tests, strict mypy on 47 source files, all 431 tests with 87% coverage, and uv source and wheel builds. Pytest reported one Pydantic field-alias warning during PostgreSQL storage testing. The earlier competing-wheel retry regression passed on rerun after separating deployment-only retries from the host behavior. The two chart modes passed Helm lint and rendering. Strict OpenSpec validation passed all 20 items. Local QA Python sources passed Ruff. Five of the twelve [tasks](tasks.md) have complete evidence. The remaining checkboxes retain their full original acceptance criteria.

## K8-10 diagnostic follow-up on 2026-12-21

The exec format error came from XML error responses installed as executables. The Linux aarch64 node had a 208-byte /usr/bin/runsc and a 227-byte /usr/bin/containerd-shim-runsc-v1. Both reported NoSuchKey for the individual release/latest/aarch64 objects. The minikube gVisor add-on image was v0.0.4 and its log reported successful enablement. Separate HEAD requests returned 404 for both old objects and 200 for gvisor.tar.zstd and its SHA-512 file. The [gVisor installation guide](https://gvisor.dev/docs/user_guide/install/) documents the ARM64 multi-file distribution. This corrects the earlier assumption of an architecture mismatch. No runtime change was made. K8-10 remains failed until the runtime is repaired and the independent marker Pod succeeds.

## K8-10 repair and repeat on 2026-12-21

**Result.** The local runtime smoke test passed twice after repair. This supersedes the earlier K8-10 failure for the running minikube profile. It does not certify host device isolation or the full Kubernetes change.

**Environment.** The Linux ARM64 node uses containerd 2.3.4 inside a rootless Podman machine. The original gVisor add-on installed XML errors in place of both executables. The [official complete archive](https://gvisor.dev/docs/user_guide/install/) for release-20261214.0 passed SHA-512 verification. The installation exposed two more problems. The Podman account lacked cpuset delegation, and its user namespace could not load the host cgroup device filter. The stable runsc rootless flag rejected the Kubernetes create operation. The operator enabled cpuset delegation for the Podman machine's user@501.service and propagated it down the minikube cgroup tree. The local minikube handler now uses the official nightly build release-20261214.0-122-g2ffd2cdfece9. Both archives were verified before use and the installed files were checked against the transferred files. The nightly archive SHA-512 is `50b1ab31f4493211202853c80669b3c5ce969cfb980d51f0d1398cfa0de5fb16b50d877032248c7bf6eb50d47d8389d35d5911cf5d3b7d60ff253df6ac6d2340`.

**Scope and limitations.** The [runsc handler configuration](https://gvisor.dev/docs/user_guide/containerd/configuration/) uses the gVisor marker, emulated-only character devices and best-effort device cgroup filtering. Enforced filtering failed with operation not permitted in this VM. The additional host-side device filter is unavailable. Use only controlled development workloads on this profile. CPU and memory control remain enabled. The default runtime remains runc and the application has no RuntimeClass override. Containerd was restarted once to load the handler configuration. The local forwarding session was reconnected. No node or VM restart was tested. Recheck after restarting the profile or reinstalling the add-on. The upstream minikube add-on itself was not patched.

**Execution.** The test helper reserved test-2 separately for each of the three cases. The slot was empty at reservation time, unlike at the end of the previous run.

| Test | Observations |
| --- | --- |
| Normal | gvisor with handler runsc reached Succeeded and printed QA-RUNTIME-OK, including a fresh run after the configuration stabilized. |
| Additional runtime proof | CRI reported handler runsc and runtime io.containerd.runsc.v1 for Pod UID b5c5e53d-df38-4f3a-86b6-4f7f0cb6f552. Inside the Pod the gVisor kernel marker was present and the reported kernel was 4.19.0-gvisor on aarch64. UID 10001 executed a Python subprocess returning 42 and a shell read of a temporary file containing QA-RUNTIME-OK. The root filesystem was read-only and no API token was mounted. |
| Absent RuntimeClass | qa-no-such-class produced skip without fallback. |
| Simulated startup failure | The intentionally absent /missing-qa-command produced a Failed event, no marker and nonzero status. This time the failure occurred at the intended command. |
| Cleanup | The proof Pod, test Pods and all three reservations were removed. Only kube-root-ca.crt remained in the Pod and ConfigMap listing. |

**Service impact.** During initial staging the memory-backed temporary filesystem caused pressure on the 2 GiB VM. The API timed out briefly and the test-1 Worker was OOMKilled once. After clearing staging from tmpfs, the same Worker Pod recovered and reported an idle heartbeat two seconds old. API, Worker and database Pod UIDs were unchanged from the start of this repair. API and database restart counts remained zero. The prior Run remained completed. The homepage and both health endpoints returned HTTP 200. No further model call was made.

The node backup of the original configuration and XML files is in `/var/lib/agentos-gvisor-20261221-0718/original`. The verified stable files and both configuration variants are retained in the parent directory. The host's two verified compressed archives and checksum files are under `dist/kubernetes/agentos-gvisor-20261221-0718/`. Use disk-backed storage for future staging. The original XML files are diagnostic evidence only.

## Application and release drills on 2026-12-21

The follow-up used a clean, local-only build checkout at `7ee85b5361c6adf751f6c60f68f976abef5e9a29` based on `3c87386`. This preserves the original worktree and index. The build inputs matched the earlier trial digest. The subsequent builder lint change uses a dictionary literal when serializing metadata. Application and chart inputs are unchanged. No registry publication or Git push was performed. Both builds used Podman 6.2.1 on linux/arm64 and the base digest recorded above. Checksum lists and archives remain under `dist/kubernetes/local-20261221-0928/{a,b}`. Both generation contracts are 1 with supported set [1].

| Field | A | B |
| --- | --- | --- |
| Local image tag | dev-20261221-0928 | dev-20261221-0928-b |
| Configuration ID | `68a24634794352f17451091bcb4e2efb121150475bda81fe7f30bdb3e321f7de` | `23b279b0fd87802a86b187ede6b9b7646d6a1cc3da3da8476b52148e6f08468a` |
| Chart | 0.1.0 | 0.1.1 |
| Image tar SHA-256 | `2d9ca575f8d76493cac6fd24cc5c4026eab16ebb623707e70e799b5abde461f0` | `b9ecc8e82400ccf9b394509f26fc109daac3e976be129d867a8784ce6051d8de` |
| Chart SHA-256 | `d8b8ab4a4723decc2341552f484d3aa05e231298c3b6655bd2dca8d8c83f5fed` | `d1a346598e13f920a7f30890081c5acfd2d4c3110b55ca0cd50e9cb88835d416` |
| Manifest SHA-256 | `6a9b74d230c3cf447c5ec37ede18639b8501f4f47c43e6f438ced58edb7b19a0` | `0746e2b5d18dcfeb1e5b62ec8f471bc37188dd1b0c3c73cccedb8b281ed5d76e` |

The following results supersede the corresponding open items from December 20. Browser checks used Chrome. The recovery and release exercises drove the same HTTP and WebSocket endpoints with authenticated clients and observed PostgreSQL and Kubernetes state directly.

| Case | Observations |
| --- | --- |
| K8-01 | Both clean bundles passed build-time image inspection and offline smoke tests, import, per-node identity and independent SHA-256 checks. Missing images and mismatched architectures were rejected again. Both Helm modes passed lint and installation and upgrade rendering. |
| K8-02 | Alice's thread `7f8e082c201242868147389b6f866ed7` waited on Architect version 1. After retiring the initial Secret and replacing both Pods the owner still signed in and received 404. Alice answered Shanghai once. The fixture received two initial model calls and a continuation. The ordinary upgrade retained two users, one workspace and one General Agent. |
| K8-03 | Eleven independent faults covered missing owner, empty password, retained empty target, missing key, empty DSN, empty or invalid key, unavailable database, public schema, conflicting path and failure after seeding. Public failed rendering. The other cases produced a failed first revision and no claims. Empty password reported AGENTOS_PASSWORD. After inspection, redaction checks and removal of only the failed release and its hooks, the corrected install provided one owner and a valid login. The post-seed fault blocks both runtime roles through missing metrics and model references and successfully reinstalled without bootstrap. The repeated CLI startup matrix also passed. |
| K8-04 | Alice downloaded a CSV with SHA-256 `d62ba50691f03421884c861273178e95d5d9d35865cca45a66a48074d50553d9`. The browser, anonymous denials and three proxy checks passed. The shared controller excludes test-4. A temporary Traefik instance watched only that reserved namespace with a reservation-owned reader binding. Its 10.244.0.200/32 source gave a successful HTTPS login, secure cookie, 13 authenticated frames, two tool receipts, three synthetic model calls and a separate guest denial. Both temporary routing resources were removed by UID. The clean real-provider trial in test-5 had no fixture or workspace connection. Run `833a3125aa074d59aa4cfc29b5aae461` completed on its first attempt with READY, glm-5.4, 5,504 input and 3 output tokens and zero tool calls. |
| K8-05 | API UID `112f2ec6-92fb-44f1-99c4-f3fc01381127` survived 1 to 2 to 0 to 1 scaling. Instances 1-4d4f6361 and 1-fc52cbe4 held separate Runs concurrently. Stage 0 started at 1797817298.613 and 1797817298.894. Architect started stage 1 at 1797817304.447. All three completed once. At zero replicas `52e01e6a596447e48c3962a104591d66` stayed queued with zero attempts and readable history, then completed once with SCALE-81. |
| K8-06 | In both modes a 24-second held model call exceeded the four-by-five-second window. With active streams and the database suspended for 48 seconds, all roles became unready, ticks advanced and Pod identities and zero restart counts were retained. Recovery delivered ONLINE-94 and new stream frames. Only the explicit stall produced a restart, then RECOVERED completed. Registration and heartbeat each returned both 500 and 503 while the database remained available. Four independent Runs stayed queued with zero claims during faults and completed once after clearing them. |
| K8-07 | SIGTERM completed DRAIN-41, then another instance claimed NEXT-42. Run `9de32d9a0ba444f0a7a9c9cf7f8ac784` was reclaimed after about 120 seconds with one durable file effect, two attempts and a single CHECK-71 answer. The external write for `472424af48cd4589a53361a9866509d3` was accepted once, followed by tool_outcome_unknown on takeover, can_rerun false and rerun_write_outcome_unknown. |
| K8-08 | The invalid host, TLS, identity and mismatched token overlays were rejected. Both TLS legs rejected bad CA and name inputs. Alice got 403, the administrator got 200 and both targets installed digest `cd22ba75b7af06a8e8e448333b5535f0e82ce6e64d3654d0ac8e86fd88e4d47c`. The new instance registered ineligible, then sent two successful ineligible heartbeats with zero claims while the download was held. Release, publication and eligibility preceded Run `f619a6b28d4242bd9daeedde1e57af5c` with one completed qa_echo receipt for PLUGIN-33. No ingress was present. |
| K8-09 | Backed up the trial schema and kept the key separately. Revisions 1, 2 and 3 ran A, B and A with generation 1. Thread `a7a2e66d6a8b4e8180a2cb81ee386ae3` retained /plan.txt at revision 1 and a pending question. The owner retained login but no thread access. Alice answered Singapore once. Base-only reinstall kept one workspace, two users, one saved connection, one thread and one General Agent. Both images rejected five incompatible states with unchanged serving UIDs. A separate Linux import trial imported twice, checked the marker, logged in as the imported owner and completed one task via its encrypted connection. Sequence failure and retry passed locally. |
| K8-10 | A fresh independent runtime Pod with A emitted QA-RUNTIME-OK. The absent class skipped and the bad command failed without a marker. Each trial released its Pod and reservation. Earlier device-filter limitations still apply. |
| K8-11 | All twelve original namespace UIDs were preserved. Simultaneous requests for test-3 produced one winner. The other trial acquired test-2. Their separate schemas ended in 15dff and 1c2f5. Cross-slot preflight rejected mismatched identity. Releasing test-3 left test-2 healthy. The original test-1 release and UAT were left alone. |

### Validation details

Locked sync, Ruff, strict mypy on 47 files, all 443 tests with 87% coverage and both uv build artifacts passed. The macOS import test substitutes a process identifier for Linux procfs. The trial Pod executed the original Linux Worker CLI. Strict OpenSpec validation passed all 20 items. The local orchestration corrected several fixture defects before the passes, including strict TLS extensions, signal handling for PID 1, transient retiring Pods, dynamic MCP tool IDs and connection inheritance in the imported Agent. A failed browser request logged a synthetic session header to the private temporary trial log. The header was removed and that disposable workspace and its sessions were destroyed. No live credentials are recorded here.

The final Job drill applied the retained A install template, B upgrade template rendered with seed values and A's stored rollback hook as separate Jobs against each of five disposable targets. All 15 failed closed. The absent schema remained absent, the unmarked table remained the sole relation, both initializing markers retained their origin and generation 2 remained unchanged. API UID `0bb040be-ae85-4043-aa84-4cb0fbfcb4dd` and Worker UID `781f78cd-82e6-4543-a3a2-8c4b58b8f53f` remained ready with zero restarts. Both reservation slots were empty after cleanup.

## Development cutover on 2026-12-21

The operator explicitly chose the existing PostgreSQL server on the Mac, the database agentos_dev and the original schema name agentos. PostgreSQL continues to listen on loopback. The minikube workloads reach it through host.containers.internal. Neither the database nor a PVC was deployed in dev.

The original schema had no version table. Direct admission correctly rejected an unmarked rehearsal database. A disposable agentos_test schema exercised an offline import, including an intentional transaction abort with the original schema restored. After the queue was idle the operator stopped the existing local managed Worker and API with SIGTERM. A private custom-format backup was checked with pg_restore. The cutover serialized schema operations, renamed the original to `agentos_before_k8s_20261221`, created a new empty agentos schema owned by a dedicated non-superuser role, and admitted it for generation 1 import. PostgreSQL restored the pre-data and post-data definitions in that transaction. The operator copied the rows, synchronized 12 sequences, compared 75 table counts and directly compared the account, encrypted model revision, task, Run and checkpoint rows. Publication of the ready import marker committed with those changes. The original schema remains available to the operator. The new role has no access to the backup schema. Both strict CLI checks passed. All 14 encrypted model revision values decrypted with the existing key before and after the switch.

Release agentos in dev uses A, chart 0.1.0, revision 1, without bootstrap. One managed Worker retains local-worker as its ID. The local operator overlay at `~/.agentos/minikube/dev-20261221/` adds the second hostname, a restricted HTTP listener for the existing Traefik source and a verified TLS connection to the API from that listener. The managed distribution client connects to the API directly over verified TLS. A local bridge preserves access to Mac loopback integrations. Use the retained Helm post-renderer on subsequent local upgrades. Recheck the controller Pod address after controller replacement. The shared controller and test-1 release were left intact.

Both `https://dev.agentos.test` and `https://dev.agentos.localhost` served the UI, liveness, readiness and callback page with HTTP 200. An unauthenticated identity request was denied. The original owner logged in with a secure cookie, received four agents and established an authenticated WebSocket. Chrome verified trusted navigation and login. Both Pods were ready with zero restarts, the managed Worker was idle with a fresh heartbeat and both Pods reached the Mac MCP health endpoint. At cutover the workspace contained three users, five model connections, 11 tasks and 16 Runs, including three awaiting input. No development conversation was submitted. The real external model receipt above belongs to the dedicated test trial. The optional Mac endpoint on port 9000 had no listener at cutover. Its saved connection remains available when that server starts.

All 12 Apply items were checked at cutover. See the subsequent [verification report](verification.md) for acceptance and publication.

## Development Worker expansion on 2026-12-21

The requested pool size is three. The development values set three standalone replicas and three separate identities for managed mode. Test slots and UAT retain their original settings. Helm revision 2 kept the original Worker and rolled the API with an expanded token map. The first HTTPS readiness sample immediately after rollout returned a non-200 response. Both hosts recovered and passed three consecutive readiness checks before revision 3 added two managed Worker Deployments. The rendered Service and Ingress remained identical to revision 1.

The original Worker Pod remained in place. Each of the three managed identities matched a distinct running Pod and sent fresh heartbeats across two observations seven seconds apart. All four Pods were ready with zero restarts. The UI and readiness endpoint returned HTTP 200 on both HTTPS hosts. The private local overlay now takes the Worker list from the development values file. No user task was submitted for the scale check.

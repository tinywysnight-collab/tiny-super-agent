# AgentOS on Kubernetes

Use this guide from the repository root. The [manual acceptance cases](../testcases/deploy-agentos-to-kubernetes.md) describe the individual trials. The operator owns namespaces, credentials, database, backups, image import and Helm. The application has no Kubernetes API permissions or mounted service account token.

## Build and load

Install uv, Python 3.12+, Podman with a running Linux machine, Helm 3, kubectl and minikube. Start with a clean checkout. Verify the current context is the local minikube profile. Match the node architecture, using linux/amd64 for x86 nodes. Keep one build ID for the entire pair and one new trial ID for each reservation.

```sh
uv sync --locked
export PROFILE=minikube REL=agentos OUT=dist/kubernetes QA=deploy/minikube/qa.sh
export PATH="$PWD/.venv/bin:$PATH"
kubectl config current-context
minikube -p "$PROFILE" status
kubectl --context "$PROFILE" get nodes -L kubernetes.io/arch
export REV="$(git rev-parse HEAD)" PLATFORM=linux/arm64
export BUILD_ID="$(uuidgen | tr A-Z a-z)"
export TAG="qa-$(git rev-parse --short=12 HEAD)-$BUILD_ID"
export IMAGE="localhost/agentos:$TAG"
export BUNDLE_A="$OUT/$BUILD_ID/a" BUNDLE_B="$OUT/$BUILD_ID/b"
export CHART="$BUNDLE_A/agentos-0.1.0.tgz"
sh scripts/build-release.sh --revision "$REV" --platform "$PLATFORM" --image "$IMAGE" --chart-version 0.1.0 --output-dir "$BUNDLE_A"
sh scripts/build-release.sh --revision "$REV" --platform "$PLATFORM" --image "$IMAGE-b" --chart-version 0.1.1 --output-dir "$BUNDLE_B"
helm lint deploy/helm/agentos -f deploy/minikube/render.yaml
helm template "$REL" "$CHART" -f deploy/minikube/render.yaml > "$OUT/rendered.yaml"
for bundle in "$BUNDLE_A" "$BUNDLE_B"; do
  (cd "$bundle" && shasum -a 256 -c SHA256SUMS) || exit 1
  minikube -p "$PROFILE" image load "$bundle/agentos-image.tar" || exit 1
  sh "$QA" check-image "$bundle/release.json" || exit 1
done
```

The builder copies only allowlisted inputs, runs locked uv in a separate stage, checks all three CLI entry points, UID 10001, static assets, schema and plugin Python environment. It checks each saved layer for secret directories and the synthetic exclusion marker. Review the manifest for the Git revision, builder, base image digest, architecture, tag, configuration ID, chart version and schema contract. Check the image history with `podman history "$IMAGE"`. For a local uncommitted trial only, append `--snapshot` to both builds. This records the base revision plus the SHA-256 of the included source files. Never promote such builds. Keep both directories intact. The local policy is Never. A missing or different image on any node stops preflight.

## Local installation

Prepare only an unused test slot. The dependency image must also be available offline. The sample below selects a real model in a fresh workspace. Use a private key file and keep credentials out of Helm values, shell arguments, diagnostic logs and the repository.

```sh
podman pull docker.io/library/postgres:16-alpine
podman save -o "$OUT/pg.tar" docker.io/library/postgres:16-alpine
minikube -p "$PROFILE" image load "$OUT/pg.tar"
sh "$QA" ensure-namespaces
export TRIAL="$(uuidgen | tr A-Z a-z)"
unset NS
sh "$QA" reserve
export NS="$(cat "$OUT/trials/$TRIAL/namespace")"
export BASE="$OUT/trials/$TRIAL/base.yaml" SEED="$OUT/trials/$TRIAL/seed.yaml"
export AGENTOS_MODEL_KEY_FILE="$PWD/.secrets/zai-key"
sh "$QA" preflight && sh "$QA" prepare --real-model
sh "$QA" preflight && helm upgrade --install "$REL" "$CHART" --kube-context "$PROFILE" -n "$NS" -f "$BASE" -f "$SEED" --wait --timeout 5m
sh "$QA" status
kubectl --context "$PROFILE" -n "$NS" port-forward --address 127.0.0.1 service/agentos-api 15184:5184
```

Stop after any error. Save the non-secret environment for subsequent terminals. Open http://127.0.0.1:15184 as owner. On macOS the operator can transfer the generated password directly to the clipboard with `kubectl --context minikube -n "$NS" get secret qa-bootstrap -o jsonpath='{.data.AGENTOS_PASSWORD}' | base64 -D | pbcopy`. Clear the clipboard after use. Run `sh "$QA" acceptance` from another terminal with the same trial settings to execute the browser acceptance against that port. Check the model receipt and usage. Restart forwarding whenever the selected Pod changes.

## Chart settings and boundaries

Use [values.yaml](../deploy/helm/agentos/values.yaml) and its [schema](../deploy/helm/agentos/values.schema.json). Supply image.ref, db.database, db.schema and runtimeSecret. Each Secret reference names a pre-existing object in the release namespace.

| Setting | Effect |
| --- | --- |
| runtimeSecret | AGENTOS_DB and a stable AGENTOS_CREDENTIAL_KEY. Use an explicit PostgreSQL URI and a dedicated non-public schema. Keep the key for encrypted connections across redeployments. |
| bootstrap.enabled and bootstrap.existingSecret | Supply AGENTOS_USER and AGENTOS_PASSWORD only to the first install hook. Retire the bootstrap Secret after storing the login privately. |
| api and worker | Independent replicas, graceSeconds, nodeSelector and resources. The API needs at least one replica. Standalone Workers can scale to zero. Size surge and connection pools against PostgreSQL limits. Optional `worker.webDnsMode` (`system` default, or `google_doh`) configures direct public web DNS on standalone and managed Worker containers only. |
| model.name, model.url and model.existingSecret | Both roles use the model name. Only Workers get the optional endpoint and AGENTOS_MODEL_KEY. Use a credential-free endpoint. |
| metricsSecret, channelMap, logDir, hopLimit and watchdogMode | API metrics token, mounted channel ConfigMap, writable telemetry location, team hop limit and Worker watchdog policy. |
| ingress | Off by default. Use a namespace-specific host, TLS Secret, optional className and explicit trustedProxyCIDRs matching controller sources. Confirm HTTPS login, secure cookies, callbacks and WebSocket origin. Only loopback forwarding is trusted by default. |
| managed | Select at installation. Provide admin, API TLS Secret, CA Secret, API token-map Secret and one distinct token Secret per Worker ID. The API receives AGENTOS_WORKER_TOKENS and each Worker gets its own AGENTOS_WORKER_TOKEN. |
| image.pullPolicy and image.pullSecrets | A registry deployment needs an immutable digest and existing pull credentials. Promotion requires a verified clean release, a tested pair and separate approval to publish. |

The [development overlay](../deploy/values/dev.yaml) sets three standalone Worker replicas and lists three identities for managed mode. Only one mode runs at a time. With managed mode enabled, the number of entries in `managed.workers` determines the pool size. A later values file replaces the entire list if it specifies the same key. To expand a managed pool, provision the additional Worker Secrets and a new API token map that retains all existing identities. Roll out the new `managed.tokensSecret` with the original Worker list first. Wait for the API and ingress to be ready before adding the new IDs.

Managed mode uses one Recreate Deployment per ID and a private ephemeral plugin directory. The Worker verifies the API Service at `https://agentos-api.<namespace>.svc:5184` using the mounted CA. An optional managed.apiServiceName selects a single same-namespace Service label. Never supply a URL. The API certificate must cover its Service name and 127.0.0.1 for local forwarding. Use HTTPS probes, verify the ingress backend independently if enabled and keep the private CA confined to Worker distribution. Validate IDs, token mapping, certificates and Service ownership before rollout. A replacement reloads published wheels before claiming work.

## Operations and recovery

Run preflight before every mutation. Keep the operator dependencies outside Helm. Each slot uses a create-only reservation and a dedicated PostgreSQL 16 instance with a PVC and fresh schema in agentos_test. Reuse only this trial's non-secret state and original namespace. When all ten slots are busy, wait. For an abandoned reservation, stop the previous operator, confirm the trial ID and live ConfigMap UID match its saved state, inspect release and resource ownership and recover with that trial's original environment. Stop on disagreement. Never take over a reservation by age. Keep dev and uat out of test commands. Use their [separate overlays](../deploy/values/) with independent roles, databases, runtime Secrets and explicit targets when promoting an approved digest.

The install hook runs init --bootstrap only on explicit first install. A retained install and every upgrade use --require-ready. Rollback uses the stored target's --check-only hook. Missing, initializing, unmarked or unsupported targets block retained startup. Among application commands, only an explicit `init --bootstrap` can resume its own incomplete `bootstrap` setup; already `ready` historical `origin = 'import'` schemas remain admitted by `--require-ready`, `--check-only`, `serve` and `worker`, while an unfinished `import` marker is rejected by both `--bootstrap` and normal startup and requires offline database recovery. Review Helm history, Pod conditions, events and sanitized hook errors before retrying. Fix rendering errors before install. For a failed first revision with no successful predecessor, uninstall that failed release after checking ownership, remove only its leftover hook Jobs, and keep PostgreSQL and Secrets. Retry with seed values only if initialization has not committed. Never uninstall a working release after a failed upgrade.

Back up the schema and preserve its encryption key separately before changing versions. Compare both manifests with the live ready generation. Use a tested pair built from the same inputs. Preserve the original revision number and the target hooks.

```sh
helm history "$REL" --kube-context "$PROFILE" -n "$NS"
sh "$QA" check-upgrade "$BUNDLE_B/release.json"
sh "$QA" preflight && helm upgrade "$REL" "$BUNDLE_B/agentos-0.1.1.tgz" --kube-context "$PROFILE" -n "$NS" -f "$BASE" -f "$OUT/trials/$TRIAL/b.yaml" --wait --timeout 5m
sh "$QA" check-rollback "$BUNDLE_A/release.json" "$REVISION_A"
sh "$QA" preflight && helm rollback "$REL" "$REVISION_A" --kube-context "$PROFILE" -n "$NS" --wait --timeout 5m
```

Helm rollback does not restore data. Stop writes and drain Workers for an incompatible change. Plan a forward migration or separately authorized restore. To reinstall against retained data, preflight, uninstall the application with Helm, inspect remaining hooks and reinstall A with base alone. Keep the managed overlay for a managed pool. Verify the original owner, connection and private thread. Only when ready to discard the whole isolated trial run `sh "$QA" cleanup`. It removes trial resources including the database volume and releases the matching reservation last. Keep the namespace.

## Diagnose availability

Use /health/live for API loop progress and /health/ready for the bounded database probe. Worker exec probes inspect an instance-specific loop tick and recent publication. Observe Ready, restart count, Pod UID and Worker eligibility independently. A dependency outage should turn readiness off without restarting the process. Check database reachability, managed registration, CA, token references and wheel delivery before forcing replacement. A drain stops new claims and lets active work settle within the grace period. With zero Workers new Runs stay queued. After abrupt loss, compare the original Run ID and next attempt, file revisions and provider ledger. A settled effect must occur once. An uncertain write needs intervention.

For a separate gVisor check, reserve a fresh empty trial with the same bundle and run `sh "$QA" check-runtime gvisor`, then clean up. A missing class is a skip. A declared runsc class requires successful execution and the exact marker. A failed shim is a runtime failure. Inspect the node architecture and the runtime installation separately. The application keeps its normal runtime throughout.

## Disposable acceptance fixtures

For controlled scenarios use a **different empty slot** with a fresh TRIAL. An empty slot can contain the default ServiceAccount, root CA ConfigMap and the permanent Traefik reader described below. The reservation command skips unrelated objects, additional bindings, trial-owned readers and mismatched Helm ownership, roles or subjects. Stop on capacity exhaustion. The real-model profile refuses synthetic commands.

* For a scripted standalone trial use `sh "$QA" prepare`. For a managed trial use `sh "$QA" prepare --managed`, then append `-f "$OUT/trials/$TRIAL/managed.yaml"` to the install or upgrade. The generated trial CA is in `$OUT/trials/$TRIAL/ca.crt`. Use it only for this trial. The API and gate use separate certificates. The gate verifies the upstream API with that CA.
* After the first install run `sh "$QA" seed-members`. This adds a loopback relay only to the disposable Deployments, then creates Alice, an encrypted model connection, the three reviewer presets and a synthetic MCP write available to Perf Reviewer. The relay forwards to the trial provider in the same namespace. It lets the client use a loopback address without weakening the normal endpoint rules. After reinstall run `sh "$QA" attach` to restore the relays without seeding. Use the qa-alice Secret for the test member. The qa-owner Secret is a private test-client copy of the initial login for replacement checks. Neither is an application runtime input.
* The scenario selector and managed gate are controlled via operator exec in the fixture Pod. Use `sh "$QA" status` for counts and safe events, and always clear holds with `sh "$QA" release`. Treat expiration as failure. The fixture records write acceptance before returning the acknowledgement. For database suspension always run `sh "$QA" db-online` during recovery, including on test failures.
* Run `sh "$QA" check-managed-config` before the managed install. Supply the path to a generated negative override to check a rejection. Run `sh "$QA" check-managed-tls` after startup. Use the local qa_echo wheel in the trial directory for upload testing. A drained managed Deployment stays at zero until it is restored during the outage drill or the test environment is removed.
* Startup and compatibility checks run inside disposable Pods. Each gets a fresh schema in the trial database. The trial database volume retains this evidence until cleanup. The additional sequence and proxy regression tests use the host test database as described in [the project guide](../AGENTS.md).


## Local failure drills and recovery

The synthetic database uses a Pod-local process namespace so the PostgreSQL postmaster can be stopped along with existing sessions. Run `sh "$QA" db-online` in a finally block. During suspension inspect Pod readiness and restart counts directly, then confirm the WebSocket resumes, a new task completes and the same instances publish heartbeats. Never use these controls on an external database. A slow model should leave the loop tick moving. A stale heartbeat should remove readiness while liveness continues.

Standalone test workloads receive a loopback relay and two explicit signals only after attaching the test fixture. SIGUSR1 blocks the main thread for the liveness drill. SIGUSR2 exits immediately for lease recovery. SIGTERM retains the application's own drain handler. Look for an unchanged Run ID with a later attempt and one settled effect after a crash. An unacknowledged external write produces `tool_outcome_unknown` and blocks rerun until a human reconciles the provider ledger. The model gate covers the 120-second lease with a 165-second deadline. A held wheel expires and clears after 60 seconds. A Worker may keep sending heartbeats while waiting for the wheel. It must become eligible before claiming its queued Run.

If a managed Worker is live but unavailable, check the client trust chain and service name from each TLS client, then the intended token reference, registered instance and plugin report. The synthetic gate verifies the API independently. Its CA and the API CA are private to the test. Check for strict certificate key identifiers and key usage. Do not relax certificate validation. Compare the names of the active Pods and ignore a retiring Pod only after its deletion timestamp appears.

## Persistent local Traefik

The operator owns one Helm release named `traefik` in namespace `traefik`. Its [local values](../deploy/minikube/traefik.yaml) select the infrastructure namespace for HTTPS check pages, dev, uat and test-1 through test-10. Each namespace binds the read-only `agentos-traefik-reader` ClusterRole to the single `traefik` ServiceAccount in `traefik`. Keep these bindings outside the application release and trial inventory. They carry no trial label or owner reference. The separate discovery role reads only cluster metadata. Limit creation of Ingresses and Secrets in this local cluster to trusted operators.

For the initial conversion, verify the minikube context, operator-owned namespaces and current release first. Save the operator values privately. Compare rendered objects with the installed release and plan for a brief connection reset. The example assumes the existing chart package in the Mac operator directory.

```sh
export TCHART="$HOME/.agentos/minikube/traefik-43.3.1.tgz"
helm lint "$TCHART" -f deploy/minikube/traefik.yaml
helm template traefik "$TCHART" -n traefik -f deploy/minikube/traefik.yaml
helm upgrade traefik "$TCHART" --kube-context minikube -n traefik --reset-values -f deploy/minikube/traefik.yaml --wait --timeout 3m
kubectl --context minikube -n traefik get pods -l app.kubernetes.io/name=traefik -o wide
```

After any controller replacement, refresh each active application's trusted proxy list with the new Pod address as an exact /32 on this IPv4 profile. For the Mac dev overlay, keep the live release image, chart, managed Workers and local post-renderer. Change only `ingress.trustedProxyCIDRs[0]`. The post-renderer also pins the bridge to that address. Verify both HTTPS hosts, the API and Worker readiness and the supervised loopback forward. On failure restore the saved controller values without obsolete trial bindings, then recheck the actual address and refresh trust again. Never assume the old address was reused.

For routine test deployments, reserve and preflight as usual. Supply an owned TLS Secret for the slot, set `ingress.enabled=true`, `ingress.className=traefik`, `ingress.host` to the slot hostname, `ingress.tlsSecret` to that Secret and `ingress.trustedProxyCIDRs` to the live exact address. Keep the trusted leaf certificate and its key private. Traefik watches matching rules as they appear and disappear. Do not upgrade it for each trial. A check page at / can return HTTP 200 with no application installed. Check `/health/ready`, a secure session cookie, the API callback path and an authenticated WebSocket with the actual HTTPS origin. Keep trial relays and synthetic service URLs out of dev and UAT.

For a previously unmarked PostgreSQL workspace stop writers, check a private schema backup and preserve the original credential key separately. Normal release commands reject an unmarked populated schema. Use a reviewed offline import into an empty target under the same schema lock. Compare rows, sequences and account identities before publishing generation 2 and origin import in the transaction. Keep the prior schema for recovery. A data rollback after new work has arrived requires a separate backup and explicit reconciliation of post-cutover writes.

## Generation 2 and optional sandbox projects

Only a ready generation-2 marker admits this release. A disabled sandbox deployment still uses generation 2. No startup, admission hook or rolling upgrade can convert a generation-1 database. First run the procedure in a disposable test environment and prove restore using a separate database.

1. Freeze model-backed traffic, ingress, Channel input and new jobs. Drain all Workers, reconcile uncertain operations and wait for pending writes. Close API access, scale all API and Worker Deployments to zero and suspend controllers that could restart them. Inspect Pods, Jobs, external services and database sessions to confirm zero writers.
2. Back up the private schema and retain its credential key separately. Compare the live marker and origin with the archived manifest. Preserve a tested independent restore point. Unknown, unready, incomplete or unmarked generations require operator investigation.
3. Use one short-lived operator Job with the generation-2 image and the original deployment environment. Provide `AGENTOS_DEPLOYMENT_MODE=kubernetes`, `AGENTOS_DATABASE_NAME`, `AGENTOS_DB_SCHEMA`, `AGENTOS_DB` and `AGENTOS_CREDENTIAL_KEY` from the existing settings and Secret. Set `restartPolicy: Never`, `backoffLimit: 0` and `args: ["init", "--migrate-generation-2"]`. The image entrypoint supplies `agentos`. This is the offline equivalent of `agentos init --migrate-generation-2`. Never include bootstrap credentials or attach the Job to Helm hooks. It takes the schema lock, checks the ready marker, applies additive changes and publishes the new marker in one transaction. On failure leave writers stopped. Diagnose and retry from the verified original marker. Repeating against a verified generation-2 schema is safe.
4. Confirm one ready generation-2 row with the original origin. Compare prior users, queues, rosters and versions and confirm old versions have no sandbox grant. Run `init --check-only`. Deploy generation 2 with `sandbox.enabled=false` first and verify ordinary work, file access and Skill discovery.
5. For a routine rollout prepare two bundles with identical source revisions and distinct tags, both supporting only generation 2. Set the second bundle's sandbox overlay after the provider checks below. Use the normal preflight and upgrade checks above. Drain again before rolling back to the disabled bundle. Reconcile all active instances before removing the capable Workers. Previously targeted jobs wait in their original queue positions until re-enabled. Untargeted jobs on independent threads can run. Preserve project volumes and published downloads. A generation-1 rollback is incompatible. Returning to generation 1 requires a separately authorized offline restore into a different database and reconciliation of later writes.

### Local OpenSandbox deployment

The optional Worker client uses OpenSandbox 1.3.1. Use a dedicated server and its ingress gateway bound to a gVisor-only workload namespace. Configure secure execd access, unprivileged Pods without service account tokens, and a policy-enforcing CNI. The Worker does not need Kubernetes API access. Keep the server and gateway reachable only from the isolated control network and Worker Pods. Local minikube 1.37 is outside the previously tested release range. Validate each deployment.

1. Reserve the application trial before provisioning adjacent resources. Create separate, uniquely named empty namespaces for the provider control plane, sandbox Pods and package cache. Export them as `CONTROL`, `BOX` and `CACHE`. Use `NS` for the application slot. Do not install the support chart in an existing namespace with unrelated workloads or conflicting policies.
2. Run `helm install support deploy/sandbox/support --kube-context minikube -n "$CACHE" --set boxes="$BOX",system="$CONTROL",workers="$NS"`. The first pass reserves the package Service, the 5 GiB local cache claim and policies. The cache holds 384 MB in RAM and up to 4 GiB on disk. Losing the node can lose both cache and project volumes. Keep independent backups.
3. Obtain the actual Service IP and issue a certificate with that IP as a subject alternative name. Install a TLS Secret named `osb-packages` in the cache namespace. Follow [the sandbox build procedure](../deploy/sandbox/README.md) using the trial namespace for both lookups. Record the certificate SHA-256 over DER, expiry, IP, image tag and the manifest digest from the node's containerd inventory. Ensure the digest reference resolves locally. Test the fixed apt, pip, npm, trust chain and NO_PROXY settings in a disposable Pod. A changed IP or certificate requires a rebuild and new profile. A proxy Pod replacement alone does not.
4. Prepare a high-entropy `AGENTOS_SANDBOX_INVENTORY_KEY` in the cache namespace Secret `sandbox-inventory`. In the application namespace supply the same key and the OpenSandbox server's `AGENTOS_SANDBOX_API_KEY` in a Worker-only Secret. Do not place credential values in chart values or release logs. The inventory Service account can inspect attachments and manage PVCs only in the designated workload namespace. The API and Worker run without service-account tokens.
5. Upgrade the support release with `--reuse-values --set enabled=true,inventoryImage="$IMAGE",image="$PIN",cacheIP="$IP",certificate="$CERT"`. The operator image is the AgentOS application image. The sandbox `PIN` is a repository with an immutable SHA-256 manifest digest. The default proxy image is a local trial dependency. Override `proxyImage` when importing it under another name. The package proxy permits selected GET/HEAD routes and rejects credential headers. For an optional CONNECT allowlist, use the [managed GitHub proxy](#approved-https-for-github-on-minikube) or an external proxy with the matching `app.kubernetes.io/name: osb-squid` selector, port 3128 and `httpsProxy=true`. Limit external proxies to approved hosts on port 443 and approved execution Pods.
6. Set application chart values `sandbox.enabled`, `sandbox.existingSecret`, `sandbox.namespace`, `sandbox.image`, `sandbox.cacheIP`, `sandbox.certificate`, `sandbox.endpoint` and `sandbox.inventory`. The endpoint is the provider server origin, and the operator origin is `http://sandbox-inventory.<cache-namespace>.svc.cluster.local:5185` in an isolated local cluster. Outside that trust boundary use authenticated TLS. Leave `sandbox.httpsProxy` empty for packages only. Check positive and negative network probes, volumes and operator cleanup before enabling the General profile. Mismatched UID or provenance blocks an operation. Inspect cleanup failures through the owner panel, restore the original claim or operator access and let the Worker retry. Never remove a same-name replacement.

The Worker retries only the short inventory checks `verify` and `attest` on transient transport failures and HTTP 502, 503 or 504. Each check has up to three attempts within 12 seconds. If a check remains unavailable before dispatch, the tool fails and releases its reservation on the live instance without extending its expiry. A later call must pass the checks again. A missing or mismatched volume still blocks access. These retries never repeat a create, delete or user command. If a dispatched operation loses its outcome, inspect the quarantined project before recovery. Use the inventory operation, attempt, failure class or HTTP status and elapsed time in the logs to investigate interruptions.

### Approved HTTPS for GitHub on minikube

The package cache and approved HTTPS have separate Services. The managed option allows CONNECT to exactly `github.com:443`. Other hosts including GitHub subdomains, numeric addresses and other ports are outside the policy. The tunnel carries encrypted traffic. It cannot limit access to particular repositories, paths or Git operations. Keep client TLS verification enabled. Git LFS, submodules and downloads that use other hosts may fail.

Use the existing support release, a policy-enforcing CNI and a Worker with the OpenSandbox adapter. Set `WORKER` to its Deployment name, for example `agentos-worker-local-worker`. On a synthetic DNS network, use the encrypted lookup below only with the authorization described in the Worker DNS section. It validates a public GitHub address with TLS before pinning it. Review the address and both rendered releases before applying.

```sh
GITHUB_IP=$(
kubectl --context=minikube -n "$NS" exec -i "deploy/$WORKER" -c worker -- python -B - <<'PY'
import asyncio
import ipaddress
import socket
import ssl
from agentos.web_fetch import resolve_google_doh

addresses = asyncio.run(resolve_google_doh("github.com"))
ip = next(addr for addr in addresses if ipaddress.ip_address(addr).version == 4)
with socket.create_connection((ip, 443), timeout=10) as conn:
    with ssl.create_default_context().wrap_socket(conn, server_hostname="github.com"):
        print(ip)
PY
)
test -n "$GITHUB_IP" || exit 1
helm upgrade support deploy/sandbox/support --kube-context minikube -n "$CACHE" \
  --reuse-values --set httpsProxy=true --set-string githubProxyIP="$GITHUB_IP" --atomic --wait
SQUID_IP=$(kubectl --context=minikube -n "$CACHE" get svc osb-squid -o jsonpath='{.spec.clusterIP}')
test -n "$SQUID_IP" || exit 1
```

The pin supplies both Squid's hosts file and its sole outbound TCP 443 destination. Refresh it with the same procedure if GitHub rotates addresses or the clone fails. A different DNS answer can also reflect load balancing. The package claim, cache TLS certificate and sandbox image are independent. For an existing externally managed proxy, keep `githubProxyIP` empty and use its Service address.

Add `--set-string sandbox.httpsProxy="http://$SQUID_IP:3128"` to the normal application upgrade with all existing overlays, secrets and post-renderer options preserved. This numeric Service address allows execution without sandbox DNS. If separately authorized, add `--set-string worker.webDnsMode=google_doh` for public web tools. Keep both selections in the local operator values for future upgrades. Check the API and every Worker after rollout.

Run the following smoke test. It starts and terminates two fresh sessions without project volumes. Observe the Pod runtime and labels in another terminal with `kubectl --context=minikube -n "$BOX" get pods -w -L agentos-network,agentos-role` and check `spec.runtimeClassName` for each. Compare the list of Pods and claim UIDs before and after the run.

```sh
kubectl --context=minikube -n "$NS" exec -i "deploy/$WORKER" -c worker -- \
  python -u -B - < deploy/sandbox/check-https.py
kubectl --context=minikube -n "$CACHE" logs deploy/osb-squid --since=3m
```

Expect a verified Git clone and integrity check, four rejected CONNECTs, no direct external connection and a successful package index lookup. The package-only session must fail to connect even with an explicit proxy. In Agents → Sandbox permission, an administrator can then choose **Packages and approved HTTPS** and **Enable General**. Select that policy revision on the intended Agent and save a new version. Existing versions and threads retain their grants. A missing or blank proxy disables the option with an explanation in both languages. Availability indicates configuration only. Rerun the smoke test to check connectivity.

To roll back, pause affected profiles, drain or recycle approved sessions and clear the application setting with `--set-string sandbox.httpsProxy=""` in the usual upgrade. Restore the operator overlay too. Once the application is ready, upgrade the support release with `--reuse-values --set httpsProxy=false --set-string githubProxyIP=""`. The flag must be a boolean. Verify the additional Service and policies disappeared and the cache claim and projects remain. Worker DNS can be rolled back independently.

### Worker direct web DNS (`worker.webDnsMode`)

Direct public web lookups (`web_search`, weather, and `web_fetch`) use system DNS by default (`worker.webDnsMode=system` or omitted). Upgrading a release never opts Workers into external DNS automatically. If the host or cluster resolver returns synthetic non-public addresses (such as `198.18.0.0/15`), operators have two options:

1. **System-mode alternative**: Restore real public DNS resolution upstream on the host or node and keep `worker.webDnsMode=system`.
2. **Explicit Worker opt-in (`google_doh`)**: Set `--set-string worker.webDnsMode=google_doh` during `helm upgrade`. This sets `AGENTOS_WEB_DNS_MODE=google_doh` on every standalone or managed Worker container while leaving the API, Jobs, sandbox Pods, cluster DNS, package proxy, network policies, and stored projects untouched.
   - **Prerequisites & disclosure**: Workers need outbound TCP/443 HTTPS egress to `8.8.8.8` / `8.8.4.4` (TLS-verified for `dns.google`). Eligible public target hostnames and the Worker's egress address are sent to Google Public DNS (`edns_client_subnet=0.0.0.0/0`); IP literals, single-label names, and `.svc`/`.cluster.local`/`.local` names are blocked locally before lookup. `AGENTOS_WEB_SEARCH_PROXY` remains independent for search and weather only.
   - **Render & verify**: Compare `helm template agentos deploy/helm/agentos -n test-1 -f deploy/minikube/render.yaml` (and with `-f deploy/minikube/managed.yaml`) against `--set-string worker.webDnsMode=google_doh` and `--set-string worker.webDnsMode=system`. After rollout, confirm every Worker Pod reports `AGENTOS_WEB_DNS_MODE=google_doh`, inspect live weather/search/fetch receipts independently of model and sandbox activity, and verify zero sandbox Pods start.
   - **Rollback**: Re-run `helm upgrade` with `--set-string worker.webDnsMode=system` (or omit the override) to roll only the Worker Deployments back to system DNS without affecting API availability, projects, or evidence.

For controlled browser checks run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_sandbox.py serve --seed-foreign --check-browser`. Omit the last option for manual work. The process prints the loopback URL, IDs and a private controls directory. Log in as owner, member, tester, outsider or foreign using the temporary password file. Supply an ordered JSON array of tool name and argument pairs in `next.json`. The fixture simulates commands without a local shell. Use the files `hold`, `lose-response`, `missing`, `fail-prepare` and `hold-cleanup` to hold or fail the indicated step. Remove the flag to release the fault. Inspect `status.json` for operation and generation IDs. Stop the fixture to drop its own schema and remove those files.

The fixture exposes the synthetic Demo/Billing Channel thread ID. Use the member login, remove the member from the test repository mapping in `channels.yaml` during a wait and restore it after checking denial. The Developer connection accepts PNG and PDF. To exercise delivery, write `[["read_file",{"file_path":"/workspace/sample.png"}],["read_file",{"file_path":"/workspace/sample.pdf"}]]` to `next.json` before submitting a message. Check the count in `status.json`. To simulate idle expiry, write `{"project":"<local project ID>","seconds":901}` to `advance.json`. The harness adjusts only this disposable project's deadlines. It renames the request to `advanced.json` or `rejected.json`. Stop with Ctrl+C. For ordered peer waits launch with `--workers 1`. Use the `hold` marker before sending a command, check for a dispatched operation, then add `lose-response` and release the hold to exercise owner reconciliation.

Use `hold-create` after allocation, `hold-files` after reading or writing bytes and `hold-stop` before termination. Append `-<project ID>` to a hold marker to pause just that project. The `lose-create` marker drops the response after the controlled provider has recorded the instance. Inspect creation and stop counts alongside the operation IDs. Use the reported foreign revision ID to check cross-workspace denial.

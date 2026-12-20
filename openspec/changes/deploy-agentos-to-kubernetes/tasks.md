# Tasks

Follow the [requirements](specs/kubernetes-deployment/spec.md), [design](design.md) and [manual casebook](testcases.md). Reproduce a failing behavior with a controlled test before changing runtime code. Keep test state in disposable schemas of `agentos_test`. The release scripts, fixtures, probe endpoints and paths in the casebook are deliverables of this change.

## 1. Package the application

- [ ] 1.1 Add a multi-stage Dockerfile, build context allowlist and image smoke tests. Build from the locked dependencies on the target architecture. Test non-root CLI startup for all roles, static assets, schema and plugin venv support. Inspect layers for synthetic exclusion markers. Document the local build in `docs/KUBERNETES.md` (K8-01).
- [ ] 1.2 Add the release builder, checksum manifest and local import checks. Document the Podman and minikube workflow. Test archive tampering, architecture mismatch and a missing node image with no registry fallback. Retain the loadable image as an actual build artifact (K8-01).

## 2. Install the release

- [ ] 2.1 Implement the Helm chart and values schema, including independent Deployments, API Service, optional ingress, identities, configuration, Secret references, resources and security contexts. Test rendered manifests with positive and negative values. Package the chart into the release bundle and document supported overrides (K8-01, K8-02, K8-03, K8-04).
- [ ] 2.2 Implement bounded installation and upgrade Jobs. Test fresh seeding, retries, retained data, an absent bootstrap Secret on upgrade and an invalid schema. Show by rendering and runtime inspection that the initial password reaches only the explicitly enabled installation Job. Document operator ownership and failure cleanup (K8-02, K8-03, K8-09).
- [ ] 2.3 Add create-only setup for `test-1` through `test-10`, `dev` and `uat` on the local minikube context. Supply distinct environment values and fail-closed database checks. Test concurrent claims, reservation conflicts, an exhausted pool, mismatched context or database, and ownership-checked cleanup. Document release promotion and abandoned trial recovery (K8-11).
- [ ] 2.4 Deliver disposable minikube dependencies and a guarded fixture launcher, including controlled model responses, test members, fixture-only Secrets, isolated PostgreSQL and cleanup. Exercise an authenticated task, live stream, download and unauthenticated denial. Document the opt-in TLS path and the separate real provider check (K8-02, K8-03, K8-04).

## 3. Check availability and recover work

- [ ] 3.1 Add bounded API health checks and Worker health reporting. First test outage, stale process state and long model calls. Verify readiness recovery without probe-triggered work or liveness restart loops. Document failure diagnosis (K8-05, K8-06).
- [ ] 3.2 Connect the current SIGTERM drain path, configure grace periods and test shutdown, one-to-two scaling, zero replicas, lease takeover and uncertain writes with deterministic fixture gates. Document expected Run and attempt evidence and prove no duplicate settled effects (K8-05, K8-07).
- [ ] 3.3 Render an optional managed pool with unique identities, private writable plugin storage and an authenticated encrypted API path. Reject duplicates in template tests. Exercise wheel delivery after replacement and document registration, readiness and recovery (K8-08).

## 4. Prove release operations

- [ ] 4.1 Add version compatibility checks, upgrade and rollback instructions, backup boundaries and uninstall guidance. Exercise two compatible bundles, refusal of an unknown schema pair and reinstall against retained data. Confirm login, stored connection and thread continuity (K8-09).
- [ ] 4.2 Provide a standalone temporary gVisor check with explicit context, runtime evidence, unsupported-profile handling and cleanup. Test pass, failure and skip classifications independently of normal AgentOS deployment. Record the actual local outcome (K8-10).
- [ ] 4.3 Run the repository checks from `AGENTS.md`, strict OpenSpec validation, chart lint and rendering, then execute the casebook on the built bundle. Record image ID, platform, chart version, checksums, observed outcomes, external blockers and cleanup. Separate real model receipts from fixture evidence and the gVisor result (K8-01 through K8-11).

## Workflow follow-up

- Publish the complete casebook and update the acceptance index after verification passes. Confirm identical copies, archive the change and check the accepted spec.
- After both branches merge, rebuild the combined revision and exercise a parked caller across Worker replacement.

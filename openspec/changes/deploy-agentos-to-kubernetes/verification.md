# Verification of deploy-agentos-to-kubernetes

Verified on 2026-12-21 against the [deployment requirements](specs/kubernetes-deployment/spec.md), [design](design.md), [tasks](tasks.md) and [manual casebook](testcases.md). The [execution record](apply-evidence.md) contains the image identities, checksums, observations and corrections. The December 21 results supersede the earlier partial run.

## Scorecard

| Dimension | Result | Basis |
| --- | --- | --- |
| Completeness | 12 of 12 tasks and 7 of 7 requirements | Every checked task has implementation and acceptance evidence. |
| Correctness | 15 of 15 scenarios across 11 cases | All cases passed. Each scenario title maps to a case in the casebook. |
| Coherence | 6 of 6 design decisions | One image, operator-owned state, explicit initialization, distinct Worker modes, independent health checks and a separate runtime probe. |

## Traceability and outcomes

| Requirement | Implementation and tests | Observed outcome |
| --- | --- | --- |
| Deliver a runnable release | `Dockerfile:1`, `scripts/release.py:27`, `scripts/release.py:126`, `tests/test_kubernetes.py:384` | K8-01 passed. Both ARM64 builds ran offline and matched the node image IDs. Wrong architecture, a changed archive and missing images were rejected. |
| Separate test, development and acceptance environments | `deploy/minikube/qa.py:41`, `deploy/minikube/qa.py:126`, `deploy/minikube/qa.py:446`, `tests/test_kubernetes.py:632` | K8-11 passed. Contention had a single winner, both distinct slots worked concurrently, cross-slot operations failed and cleanup preserved the other installation. |
| Install a workspace from explicit configuration | `src/agentos/deployment.py:31`, `src/agentos/store.py:704`, `deploy/helm/agentos/templates/jobs.yaml:1`, `tests/test_kubernetes.py:457`, `tests/test_kubernetes.py:485` | K8-02 through K8-04 passed. Restart preserved private history and the waiting question. Eleven configuration faults failed safely. Corrected installs did not duplicate seed data. HTTPS, downloads, origin checks, stream authorization and the real model path passed. |
| Operate independent workloads | `deploy/helm/agentos/templates/workloads.yaml:3`, `src/agentos/api.py:131`, `src/agentos/health.py:16`, `src/agentos/worker_plugins.py:205`, `tests/test_kubernetes.py:121` | K8-05, K8-06 and K8-08 passed. Standalone scaling preserved the API Pod. Both 48-second database outages recovered without restarts. A forced stall triggered recovery. A new managed instance loaded its published plugin before claiming work. |
| Preserve work through replacement | `src/agentos/runtime.py:407`, `src/agentos/store.py:4223`, `src/agentos/store.py:5890`, `deploy/minikube/checks.py:51`, `tests/test_kubernetes.py:884` | K8-07 passed. Drain completed the active task. Lease recovery produced two attempts, one file effect and one answer. An uncertain external write required intervention and could not be rerun. |
| Upgrade and remove an application release safely | `src/agentos/deployment.py:86`, `deploy/minikube/qa.py:346`, `deploy/minikube/qa.py:371`, `tests/test_kubernetes.py:264`, `tests/test_kubernetes.py:921` | K8-09 passed. Upgrade, stored-hook rollback and retained reinstall preserved data. All 15 negative Jobs rejected incompatible state without changing live Pods or target data. Repeated offline import retained one usable workspace. |
| Assess sandbox runtime support independently | `deploy/minikube/qa.py:45`, `deploy/minikube/qa.py:485`, `tests/test_kubernetes.py:402` | K8-10 passed. The runsc Pod emitted QA-RUNTIME-OK. A missing class skipped and a simulated failure failed as intended. All temporary Pods were cleaned up. |

## Verification scope

- Chrome exercised the real provider path. Run `833a3125aa074d59aa4cfc29b5aae461` returned READY from glm-5.4 with 5,504 input tokens, 3 output tokens and zero tool calls. Separate controlled ingress and plugin trials recorded actual tool receipts.
- The recovery and release cases used authenticated HTTP and WebSocket clients, Kubernetes status and database observations. Individual UI clicks were not repeated for each fault. The existing minikube profile and its original test-1 release remained in place while independent reservations isolated the trials.
- The Linux import check ran the CLI twice in one isolated Pod. The macOS test substitutes a process identifier for Linux procfs. The Linux trial ran the original Worker CLI. The separate retained install, upgrade and rollback checks executed actual Jobs for each of five unsafe targets.
- The dev deployment used the same local release A and the existing Mac PostgreSQL database. Revision 3 has one API and three distinct managed Workers. Two heartbeat samples verified all three identities. Both HTTPS hosts passed final UI and readiness checks. No synthetic development task was submitted.
- The runtime result covers a controlled marker workload only. This rootless development VM lacks additional host device filtering. The change does not enable sandbox execution for Agents. The combined parked-caller exercise in the [workflow follow-up](tasks.md#workflow-follow-up) depends on the separate delegation change merging.

## Repository checks

Locked uv sync, Ruff, strict mypy on 47 source files, all 444 tests with 87% coverage and both uv build artifacts passed. The development configuration test first reproduced the one-Worker setting and passed after the overlay changed. A subsequent isolated test invocation exposed an import that relied on an earlier test changing the Python path. After scoping the operator path to the test fixture, the single test and all 49 Kubernetes tests passed independently. Helm lint and install and upgrade rendering passed in both modes. Strict OpenSpec validation passed all 20 items.

## Findings

- Critical issues — none.
- Warnings — none.
- Suggestions — none.

All checks passed. Ready for archive.

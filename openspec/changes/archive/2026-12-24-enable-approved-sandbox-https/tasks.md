# Tasks

See the [manual casebook](testcases.md). Reproduce behavior changes with failing tests first.

## 1. Profile availability

- [x] 1.1 Add API and editor coverage, expose only a configuration flag, disable unavailable HTTPS and localize the explanation. Verify both languages, missing and present configurations and stale requests against HA-01 and HA-02.

## 2. Restricted HTTPS service

- [x] 2.1 Add chart render regressions and an optional exact-host proxy with scoped ingress and egress. Check the disabled and enabled renders and document activation and rollback for HA-03 and HA-04.

## 3. Deploy and exercise both paths

- [x] 3.1 Check existing application and support overrides, upgrade local support and application releases with explicit Worker DNS and proxy settings, and verify HA-02 and HA-05 with health and live weather evidence.
- [x] 3.2 Run the allowed clone, denied controls and package-only isolation on real gVisor sandboxes, inspect proxy evidence and clean up the disposable sessions in HA-03 and HA-04.
- [x] 3.3 Run project checks, assess HA-01 through HA-05 and record results and gaps in the verification report. Publish the casebook only after a pass.

## 4. Public JSON

- [x] 4.1 Reproduce the JSON refusal with failing tests. Support bounded UTF-8 JSON and verify safe failures, evidence and unchanged transport controls in JF-01 and JF-02.
- [x] 4.2 Update model, editor and README descriptions. Check translations and asset versions in JF-01.
- [x] 4.3 Deploy locally and compare extended weather from the deployed Worker and real Agent to the public Beijing forecast in JF-03.

## 5. Thread sidebar

- [x] 5.1 Reproduce the obstructing sandbox card in the browser. Move it to the existing right sidebar after Thread members, initially collapsed. Preserve assignment and project actions in SP-01.
- [x] 5.2 Check keyboard, draft, localization, file access, permissions and recovery on desktop and phone in SP-01 and SP-02.

## 6. Final deployment and verification

- [x] 6.1 Deploy the combined application image, verify active controls, profile configuration, real JSON retrieval and health, and confirm the release retains the original network boundaries.
- [x] 6.2 Run combined project checks. Reconcile findings across HA-01 through HA-05, JF-01 through JF-03 and SP-01 through SP-02. Refresh the verification report and publish the complete casebook on a pass.

# Persistent test ingress acceptance

## Setup

Use the local minikube operator account from the repository root, the Python environment, Helm 3, kubectl and a checked local image bundle. Follow the build exports in `docs/KUBERNETES.md`. Set `PROFILE=minikube`, `REL=agentos`, `OUT=dist/kubernetes`, `QA=deploy/minikube/qa.sh`, `BUNDLE_A` to the selected bundle and `IMAGE` to its release.json image. Check the current context. Save only non-secret evidence. Each reservation requires a fresh `TRIAL` from `uuidgen | tr A-Z a-z`. Unset `NS` before reserving, then export the actual slot from the recorded namespace file. Do not use dev or uat for trials.

## PI-01 — Reuse a slot with a persistent reader

**Prerequisites** The operator has installed the shared controller with `deploy/minikube/traefik.yaml`. Use test-1 and test-10 if free. Substitute the first available slot for an occupied one throughout the case and leave the other operator’s reservation intact.

1. Record the reader UID, subjects and role in each test namespace with `kubectl --context minikube -n test-1 get rolebinding agentos-traefik-reader -o yaml`, changing the namespace for each slot.
2. Run `sh "$QA" reserve test-1` and `sh "$QA" preflight` with the selected slot exported. In a separate terminal try the same slot with a different trial ID. Repeat on test-10 with fresh IDs.
3. In each winning terminal, run `sh "$QA" cleanup`. Inspect the reservation and reader. Confirm the slot can be selected again.

**Expected evidence** Record the original and final reader UIDs and the winning reservation UID. Only one claimant succeeds per slot. No test-specific objects remain and reader UIDs are unchanged.

## PI-02 — Reject an unexpected occupant

**Prerequisites** Use an isolated operator checkout for the binding variants. Use only an unused test slot for the live occupancy check.

1. Run `uv run pytest -q tests/test_kubernetes.py -k 'reader or reservations or concurrent_slot'`. Inspect cases with a different role, subject, release, another resource, a reservation and a trial owner.
2. Hold one reservation as in PI-01. From another terminal with NS unset and a different ID, run `sh "$QA" reserve`. Record its chosen namespace and clean up that second reservation with its own settings.
3. Check that the first reservation is intact. Release it using its own settings. Never edit an active reader or release a different trial.

**Expected evidence** Record the test output and namespace selections. A mismatched binder blocks selection. Automatic allocation skips the occupied namespace and explicit allocation fails there.

## PI-03 — Discover and retire a test route

**Prerequisites** The operator records the controller, Worker and API identities, image references and development HTTPS readiness. On first installation, follow `docs/KUBERNETES.md` to set the exact new proxy address during the approved cutover. Use a trusted local certificate and a fresh reserved slot.

1. Inspect the controller namespace arguments and check Ingress watch access for its service account in dev, uat and all ten test namespaces. Record identities again after the initial conversion.
2. Run the slot preflight. In the reserved namespace create a disposable HTTP Pod serving the text `PI-ROUTE-OK` at `/pi-ready`, a ClusterIP Service and a local TLS Secret for the slot host. Label these and the following Ingress with the trial ID. Use a credential-free Pod with service account token mounting disabled.
3. Confirm `https://test-10.agentos.test/pi-ready` returns no marker before the rule exists. Substitute the current namespace in this URL. Add an Ingress with class traefik, the matching TLS Secret and host, and path /pi-ready to that Service. Retry for up to 60 seconds and require HTTP 200 with the exact marker.
4. Delete only the recorded Ingress by UID. Wait for the marker to disappear. Remove the owned fixtures, run trial cleanup and compare the reader, controller and dev identities. Check both development HTTPS hosts at /health/ready.

**Expected evidence** Record the authorization results, HTTP statuses and marker, final resource names and identities. A check page at / cannot substitute for a successful route. The marker appears and disappears without a new controller rollout. Development stays ready throughout the test route changes. If the initial controller conversion fails, follow the recovery instructions before starting another trial.

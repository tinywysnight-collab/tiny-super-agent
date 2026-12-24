# Approved HTTPS, public JSON and sandbox projects

## Network and profile setup

Use the release and sandbox procedures in `docs/KUBERNETES.md`. Record the revision, role, case ID and sanitized evidence for each step. Use a disposable schema in `agentos_test` for mutating UI and API checks. For live checks use only the authorized local release, public inputs and fresh disposable provider sessions. Keep credentials, private queries and command output containing environment data out of evidence.

For HA-01 and HA-02, run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_sandbox.py serve --seed-foreign --https-proxy missing` from the repository root. Use the printed loopback URL and temporary password file for the owner and member roles. Stop with Ctrl+C between runs. Repeat with `blank` and `configured`. The optional `--check-browser` runs the browser checks automatically. Inspect the authenticated profile requests in the browser network panel. For the direct creation checks repeat the profile POST with the requested network and expected revision on this isolated fixture, or run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/test_sandbox.py -k approved_https`.

For HA-03 and HA-04 use `deploy/sandbox/check-https.py` as documented in `docs/KUBERNETES.md`. Keep Pod and proxy logs for the test interval only. The probe terminates both sessions even when a command fails. If interrupted, check the recorded project IDs and reconcile any leftover test sessions through the operator.

## HA-01 — Keep package access available without a proxy

**Setup and roles** — Administrator and member on the isolated API with the sandbox feature on. Use the controlled provider in `tests/acceptance_sandbox.py`. Run once without the proxy setting and once with only whitespace.

1. As administrator open the Agent profile settings, inspect the policy choices and switch between English and Simplified Chinese.
2. Send `POST /api/sandbox/profiles` with `{"network":"approved_https","expected_revision":1}` when the highest revision is 1. Adjust the revision to match `GET /api/sandbox/profiles`. Expect 422 and an unchanged profile count. Create a package-only revision.
3. Sign in as member and try the same mutation with the latest revision. Expect 403.

**Expected** — Discovery signals unavailable without any endpoint. The unavailable choice stays disabled with a localized explanation. Direct submission fails without a new revision. Packages still work. A member cannot create revisions.

**Evidence** — Flag, translated control states, status codes and revision counts.

## HA-02 — Enable a distinct approved profile

**Setup and roles** — Same isolated administrator with a configured test proxy and an existing package-only revision. Use the operator for release checks.

1. Open Agents → Sandbox permission and inspect `approved_https_available` in `GET /api/sandbox/profiles`. Select Packages and approved HTTPS and enable General.
2. Inspect the new revision and compare the original grant and pinned thread. Check the discovery payload for leaked proxy details.
3. On the deployed release confirm the API and every Worker have the operator setting. Open Agents → Sandbox permission in a fresh browser tab on the deployed release. Check that the approved choice and Enable General are enabled without submitting.

**Expected** — The new profile records approved HTTPS, older policies remain intact and the UI never receives the endpoint.

**Evidence** — Policy names, status, original pin and configuration-presence checks.

## HA-03 — Clone an allowed repository and deny other traffic

**Setup and roles** — Operator with the approved proxy enabled as in `docs/KUBERNETES.md`. Start a new approved HTTPS execution session through the deployed Worker adapter and record its gVisor runtime and policy labels.

1. In an empty directory run `git -c http.version=HTTP/1.1 clone --depth 1 https://github.com/octocat/Hello-World.git checkout`. Verify the README, capture HEAD and run `git -C checkout fsck --no-dangling`.
2. Use curl via the same proxy to request `https://example.com/`, `https://api.github.com/`, `https://github.com:8443/` and `https://1.1.1.1/`. Record the CONNECT response for each.
3. Repeat the numeric request with proxy bypass and a short timeout. Check the proxy log and terminate the disposable session.
4. In a fresh approved session, repeat step 1 using `git clone https://github.com/octocat/Hello-World.git checkout` with the default Git transport and full history. Verify the same checks and terminate this session.

**Expected** — Ordinary TLS verification succeeds for the Git clone only. Each rejected tunnel yields 403. Direct external traffic fails and no proxy log records a successful off-list connection.

**Evidence** — Runtime class, commit ID, file check, Git integrity result, proxy statuses, direct result and cleanup.

## HA-04 — Preserve package-only isolation

**Setup and roles** — Operator with a separate package-only execution session and the numeric proxy Service address.

1. Verify that no approved HTTPS proxy is injected. Check access to an existing package index through the package service.
2. Set curl's proxy argument explicitly to the CONNECT Service and request GitHub with a bounded connect timeout. Inspect Service port and policy selectors.
3. Terminate the disposable session. Compare the package PVC and existing profiles before and after deployment. Render support with the new feature disabled.

**Expected** — Packages remain available. The proxy cannot be reached by the package-only Pod. The PVC and profiles remain intact. Default rendering adds no CONNECT service.

**Evidence** — Index response, failed proxy connection, scoped policy, release differences and cleanup.

## HA-05 — Retrieve public information on a synthetic DNS network

**Setup and roles** — Operator with the existing development system-mode baseline and the authorized encrypted DNS override. No sandbox is needed.

1. Record the previous Worker DNS mode and the synthetic-address refusal for a public sample. Apply the local Worker override and check all Worker Pods and the API health endpoint.
2. Call the deployed Worker weather tool with the city Beijing, including its Simplified Chinese spelling. Fetch `https://wttr.in/Beijing?format=j1` independently. Run a web search for “Python zoneinfo documentation” and fetch `https://www.weather.com.cn/weather1d/101010100.shtml` as HTML.
3. Check the result for resolved location, temperature, timestamp, condition and source. Confirm the web calls do not start a sandbox and a request for `https://198.18.0.1/` still fails locally with `fetch_destination_denied`.

**Expected** — Both calls succeed on public sources with the original destination checks. Cluster and host DNS and default chart values are unchanged.

**Evidence** — Per-Worker mode, source, observation time and units, fetch status, refusal and sandbox count.

## Web fetch JSON setup

Use a disposable PostgreSQL schema under `agentos_test` for any state-changing checks. Keep real credentials, private prompts, response bodies and URL query values out of the evidence. Public inputs below are test data. Use the local deployment guide in `docs/KUBERNETES.md` and the API and Worker startup instructions in `README.md`.

## JF-01 — Read a public forecast as JSON

**Setup and roles** — Tester with an isolated workspace and a web-enabled Agent. An administrator can inspect the Agent editor. Use `tests/test_web_fetch_and_evidence.py` with the controlled public network backend for reproducible MIME and receipt checks.

1. Inspect the web group and the web_fetch description in English and Simplified Chinese. Check that the model definition mentions JSON.
2. Run `uv run pytest tests/test_web_fetch_and_evidence.py -k fetch_json` against the test database. Inspect the success case with a UTF-8 JSON media type, compression and a query value. Compare the returned text with the fixture, including non-ASCII data and literal Unicode separators.
3. Inspect the result shape and sanitized tool diagnostics. Compare with the public forecast run in JF-03.

**Expected** — JSON is advertised. The text is unchanged, untrusted and bounded. The media type is application/json, the title is absent or null, timestamps and truncation status are present. The diagnostic record omits both body and URL query.

**Evidence** — Definition, locale checks, MIME, count, source host, truncation flag and test outcomes.

## JF-02 — Limit and reject unusable JSON safely

**Setup and roles** — Test operator with the same isolated test setup. Use the fake streams in `tests/test_web_fetch_and_evidence.py`. This case supersedes the JSON rejection example in historical SC-10. Use an octet stream as the unsupported type.

1. Run `uv run pytest tests/test_web_fetch_and_evidence.py`. Check the cases for a complete JSON string above 24,000 characters, invalid UTF-8, broken syntax, nonstandard numeric constants and a decoder nesting error. Check both a gzip stream with the trailer removed and two concatenated gzip members whose first member alone is valid JSON.
2. Compare responses to oversized compressed and declared bodies and a redirect to a private target. Inspect the dial log and failure codes. Check that the octet stream fails.
3. Repeat the valid forecast call from JF-01 after the failure cases.

**Expected** — A long valid document yields a flagged prefix of 24,000 characters. Malformed documents return a safe error without body data. Missing trailers and additional compressed members return `fetch_network_error` without exposing a partial document. Wire and decoded limits, address validation and redirect controls remain effective. A subsequent valid request succeeds.

**Evidence** — Test names, safe errors, text lengths, truncated flag, denial before any private connection and subsequent success.

## JF-03 — Read a public forecast as JSON on the deployed release

**Setup and roles** — Operator with the local minikube release, external DNS authorization and an isolated real-model Agent with web access. Preserve all operator settings and existing profiles. For the full cluster exercise, use the real-model test slot procedure in `docs/KUBERNETES.md` with a fresh trial, enable `worker.webDnsMode=google_doh` on the test release and create a web-only Agent. Use this public URL in both paths.

`https://api.open-meteo.com/v1/forecast?latitude=39.9075&longitude=116.39723&current=temperature_2m,relative_humidity_2m,wind_speed_10m&daily=temperature_2m_max,temperature_2m_min&timezone=Asia%2FShanghai&forecast_days=1`

1. Confirm the application Pods are ready, the API passes health checks and Workers retain their authorized resolver. Run the deployed Worker's web_fetch on the URL. Check the body before drawing conclusions about values.
2. Ask an isolated Agent in Simplified Chinese to use web_fetch on that URL and report today's high, low, current humidity and wind speed for Beijing with units and times. Check that the model really called the tool.
3. Compare its answer against the forecast for the same date and observation time. Inspect the sanitized successful receipt. Check there were no sandbox operations. Confirm that a nonpublic destination still fails and an ordinary HTML fetch succeeds.
4. Close test processes, remove only the disposable test schema and run the guarded QA cleanup for the reserved slot. Recheck release health.

**Expected** — All four values are present and numeric with provider units. Daily temperatures refer to the local forecast day and humidity and wind refer to the current interval. Valid data reaches the model without logging the body in diagnostics. The prior release's network restrictions remain.

**Evidence** — Release revision, readiness, local day and observation time, values and units, successful tool metadata, refusal code, cleanup and any skipped steps.

## Thread sidebar setup

Use the isolated provider and disposable PostgreSQL schema from `tests/acceptance_sandbox.py`. Run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_sandbox.py serve --seed-foreign`. Use the printed loopback URL, thread IDs and temporary password file. Stop with Ctrl+C to release the fixture. Add `--check-browser` for an automated run. Include `--history two-used` for the recovery variant. Do not delete real projects.

## SP-01 — Hide and reopen project controls without changing the sandbox

**Setup and roles** — Owner and member in the sandbox-enabled fixture. Use a desktop viewport and a project with an assignment. Use the controlled provider for confirmation checks.

1. Open the thread. Locate Sandbox projects between Thread members and Task threads on the right. Inspect the message column and check that only one project section exists.
2. Type an unsent draft. Focus the project heading and press Enter. Open View files, inspect the available file controls and close the file list.
3. Collapse and reopen the heading. Confirm the project assignments and draft remain. Open More as owner, start an available confirmation and switch language. Cancel without committing.
4. Sign in as member. Confirm project visibility and the absence of owner-only delete and recycle controls. In the two-used-project history fixture reopen the section, enable access and check the available restore choices before selecting the test project.

**Expected** — Initially only the heading is visible. Toggling the section is independent of other panels and preserves assignments. The content stays inside the sidebar. Draft, permissions, confirmation and history behavior survive redraws.

**Evidence** — Section count, relative position, expansion state, draft, control visibility by role and recovery result.

## SP-02 — Use the project section on a phone

**Setup and roles** — Owner or member with the same fixture at 390 by 844 pixels. Use both English and Simplified Chinese.

1. Open Task threads using the phone toolbar. Locate the sandbox heading and toggle the disclosure.
2. Scroll the section to the project controls. Verify the panel fits its container and does not cover the message column. Switch language with an unsent draft and check the localized heading.
3. Close the panel area and return to the composer. Reopen Task threads and verify the current project controls remain accessible.

**Expected** — A single phone entry opens the existing panel area, controls wrap and are reachable, and no floating card remains after dismissal. The unsent draft is unchanged.

**Evidence** — Viewport, localized headings, open and closed states, widths and draft preservation.

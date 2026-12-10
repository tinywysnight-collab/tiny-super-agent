# Super Agent workspace

A Python workspace for configuring agents, dispatching asynchronous tasks, and collaborating in invitation-only threads. The interface starts in English and supports 简体中文.

## Run locally

Install Python 3.12+ and uv. From the project root:

```sh
uv sync --locked
export AGENTOS_USER=owner
read -rs 'AGENTOS_PASSWORD?Choose the initial workspace password: '  # zsh
export AGENTOS_PASSWORD
uv run agentos init
uv run agentos serve --port 5184
```

Open [the workspace](http://127.0.0.1:5184/). Initializing again preserves the account, agent versions, and history. The initial password is only used when the database is empty. The database defaults to `.agentos/workspace.sqlite3`. Set `AGENTOS_DB` in both processes for a different database. On a reverse proxy, use HTTPS with `AGENTOS_HTTPS=1` and preserve the request host and scheme.

In a second terminal from the same directory, start the single-slot Worker:

```sh
uv run agentos worker
```

The Worker uses the OpenAI-compatible Z.AI Coding endpoint `https://api.z.ai/api/coding/paas/v4` and model `glm-5.4`. Store the API key as a single line in `.secrets/zai-key` or set `AGENTOS_MODEL_KEY_FILE` to a private file. `AGENTOS_MODEL_KEY` or `ZAI_API_KEY` can also supply the key. Set `AGENTOS_MODEL_URL` and `AGENTOS_MODEL` to override the endpoint and workspace default. Keep the same default model in the API and Worker environments. Public GitHub README reads and Open-Meteo weather lookups require outbound HTTPS. Agent versions only grant the tools selected in their definition.

Use the Agent editor to change a display name. A name-only save sends `PATCH /api/agents/{id}` with `{"name": "..."}` and keeps the current execution version. Clients can also send a full definition with `PUT /api/agents/{id}`. Changing instructions, model, enabled tools or selected workspace subagents publishes a new execution version. Existing tasks keep their bound ID and version and show the current name. Published messages and routing events keep their original text.

### HTTP MCP and PR tracking

In **Connections**, the plugin administrator registers a Streamable HTTP endpoint and discovers its tools. An author can then select individual tools in the Agent editor. Use HTTPS for remote services. HTTP on loopback is supported for local testing. Published tools use the initiating member's Execution credential; a thread invitation also shares previously published results.

Generate a Fernet key once with `uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` in a private terminal. Supply that value through `AGENTOS_CREDENTIAL_KEY` to the API and all Workers and retain it across restarts. Persisted provider tokens and OAuth client secrets are encrypted with this key. For OAuth, register the API's public origin plus `/api/mcp/callback` as the callback URL and enter the client ID and secret in the registration form. For a separate authorization service enter the registered issuer. Provide the scopes configured for this client and repository in the scopes field. For the hosted GitHub service use `https://api.githubcopilot.com/mcp/`. Store bearer tokens through the personal connection form.

Use **GitHub Sync connection** for a separate fine-grained PAT with read access to the tracked repository's contents, issues and pull requests. In Router ask an Agent to track a full GitHub PR URL. The first sync is due immediately and the default interval is one minute. In the thread, ask to change the interval or keep tracking. A paused tracking card lets a member claim just that task after connecting their own Sync account. Pending reviews identify the PR and offer explicit destinations for a reply. A write requires an authorized publishing tool and the approver's Execution grant.

For an isolated local test, run `uv run python tests/mcp_fixture.py --port 5190` and open `http://127.0.0.1:5190/` for the fixture identities and addresses. Choose a fixture endpoint ending in `/anonymous`, `/bearer` or `/oauth`. Enable the GitHub checkbox to exercise its thread entry experience. This provider sends no traffic to GitHub. `tests/test_mcp_connections.py` exercises discovery, protected calls, OAuth and Worker handoff against the fixture.

For deterministic PR tracking acceptance, set `AGENTOS_GITHUB_TEST_API=http://127.0.0.1:5190` and `AGENTOS_GITHUB_TEST_CLOCK=/tmp/super-agent-pr-clock` on the disposable API and Workers. Start the fixture with `uv run python tests/mcp_fixture.py --port 5190 --clock-file /tmp/super-agent-pr-clock` before starting Workers. The control page changes repository access, commits, comments, write access, catalog contents and the poll clock. Select the operation and PR, then **Apply**. Its ledger identifies actors and operations. For a renewable Sync connection use a GitHub App user token and its optional refresh token, with the app's `AGENTOS_GITHUB_SYNC_CLIENT_ID` and `AGENTOS_GITHUB_SYNC_CLIENT_SECRET` in Worker and API environments. For the local fixture use dummy app values, `alice-sync` and `alice-sync-refresh`. Select **expire** for Alice to expire only the fixture's Sync access token. For OAuth Execution, a fixture access token lasts 120 seconds. A valid refresh grant renews on demand.

Run `uv run python tests/acceptance_mcp_skills.py` for a self-contained browser acceptance with a local provider, fixture model, fresh API and two successive Worker processes. It checks the selected skill and reference, browser consent, the original thread and the single authenticated MCP read.

### Workspace skills

In **Skills**, the plugin administrator can drop a ZIP, choose **Preview skill**, inspect the instructions and references, then select **Publish skill**. A ZIP supports one SKILL.md with YAML name and description fields, plus UTF-8 Markdown or plain-text references. Package the files at the root or in a single enclosing folder. Select the desired skill and release on the Agent creation or editing form. Publishing a new release leaves existing selections intact. The Worker reads relevant files on demand using read_skill. Procedures share the Agent's existing tool permissions.

### Worker checkpoints and upgrades

The Worker runs configured Agents with Deep Agents. The pilot uses Deep Agents 0.7.46, LangGraph 1.2.25 and the SQLite checkpoint package 3.1.3. Install the tested dependency set with `uv sync --locked`. Each thread has a virtual filesystem. An engine-provided helper uses the calling Agent’s business tool permissions. Workspace Agents selected under **Subagents** receive independent assignments and run with their own version, model and tools. The editor also configures weather, GitHub README and published wheel tools.

Set the same `AGENTOS_DB` for the API and every Worker. Workers also need read/write access to the sibling directory `<database filename>.checkpoints/`. With the default database, each execution attempt writes `.agentos/workspace.sqlite3.checkpoints/<thread_id>/<lease>.sqlite3`. The workspace database records the accepted checkpoint and pending interrupt when a run finishes or asks a question. A replacement Worker can therefore resume a waiting thread using the answer and the original Agent version.

For an upgrade pilot, stop the old processes and retain the original release, workspace database, sibling checkpoint directory if present, and Worker plugin environments. Start the new API and Workers against a separate copy of the workspace or a newly initialized database. An existing thread without a checkpoint starts from its stored messages and valid tool receipts. To roll back, stop the pilot and restart the retained release against its original database and plugin directories. Keep the pilot data separately if you need its conversations.

## Distribute a Python tool to Workers

The first release supports Workers running as ordinary service accounts on a VM or local machine. Set up a managed Worker pool before the first upload. All processes still use the same SQLite workspace database. Wheel delivery uses the API over HTTP and each Worker needs its own writable plugin directory. Use HTTPS when the service connection leaves the host.

1. Choose one existing workspace username as the plugin administrator. On the **API process**, set the following deployment variables and start `uv run agentos serve --port 5184`. Replace the example token placeholders with distinct secrets. Keep the token map in the API's environment. Leaving `AGENTOS_PLUGIN_ADMIN` empty disables management.

   ```sh
   export AGENTOS_PLUGIN_ADMIN=owner
   export AGENTOS_WORKER_TOKENS='{"vm-a":"<token-a>","vm-b":"<token-b>"}'
   ```

2. Run the following in the **first Worker’s terminal**. In a separate terminal, run it again with `vm-b`, its own token and its own directory. Set `AGENTOS_DB` in every process if you selected a custom database. Each managed Worker registers before claiming work. When moving an existing deployment to managed mode, replace the standalone Worker with these processes.

   ```sh
   export AGENTOS_API_URL=http://127.0.0.1:5184
   export AGENTOS_WORKER_ID=vm-a
   export AGENTOS_WORKER_TOKEN='<token-a>'
   export AGENTOS_PLUGIN_DIR=.agentos/plugins/vm-a
   uv run agentos worker
   ```

3. Build the [example timezone wheel](examples/timezone_tool/pyproject.toml) with `uv build --wheel --out-dir dist examples/timezone_tool`. Sign in as the configured administrator, open the plugin management page, select the resulting `.whl` and upload it. The page shows each target Worker, errors and a retry button for failed installations. Upload trusted code only. Plugins and their dependencies run with the Worker service account's permissions.

4. Keep an Agent creation or edit form open in another account. Once all target Workers load the wheel, **Time zone converter** appears unchecked. Select it and save. Start a new thread and ask it to convert `2026-01-12 09:00 Asia/Shanghai` to `America/New_York`. The tool receipt should read `2026-01-11 20:00`. Earlier threads keep the tool list of their original Agent version.

Subsequent new wheels load while the API and Workers are running. Each release is identified by its SHA-256 digest. Reuploading identical bytes reuses the release. Uploading selects the Workers that can claim tasks at that moment. A selected Worker that disconnects stays in the target list until it returns or explicitly drains. A Worker already offline at upload catches up when it returns, before it can claim tasks. Each manual retry starts a new installation attempt for that Worker. The first release supports new packages. Package upgrades and Kubernetes image rollouts are deferred.

When updating an existing installation to the attempt-aware protocol, update the API first and then restart its Workers with the same stable IDs and plugin directories. The API migrates existing installation records at startup.

### Tool package contract

Publish a standard Python wheel with one or more entries in `[project.entry-points."agentos.tools"]`. Each entry name is a unique model tool ID. The entry points to a dictionary with `label`, `description`, `parameters` (an object JSON Schema), and `call` (an async function accepting one argument dictionary and returning a JSON-serializable result). The Worker verifies and loads the complete package before reporting readiness. See the [example implementation](examples/timezone_tool/src/agentos_timezone/__init__.py).

## Share a thread

1. From the same project and database, run `uv run agentos add-member teammate`. Enter a password for the new account at the prompt.
2. Sign in as the task creator and open a thread. Find its member list above **Task threads**, or at the top of the thread on a narrow screen. The list identifies the creator and includes invited members as soon as they join. Use **Invite a teammate** there and enter `teammate`. The invitation gives this member access to the full conversation and lets them reply. Other tasks stay private. Click a section heading to expand or collapse its members, tasks or conversation tree.
3. In a separate browser profile or private window, sign in as `teammate`. Open the shared task from Router and send a reply. Both accounts see the author, reply and subsequent Agent response.
4. To try two windows of the same account, open two regular windows in one browser profile. Published messages sync automatically. Unsent drafts stay in the window where they were typed.

If you deploy behind a reverse proxy, forward WebSocket upgrades on `/api/events` to the API.

## Try the two agents

1. Log in. Switch to 简体中文 in the account menu. In Agents, create a GitHub reader and enable **GitHub README**. Save its instructions and open its detail page.
2. From Router, send “查一下天气” to General Agent. While it waits for the city, send a second message asking for setup steps in a public GitHub README. Router selects a registered agent from its instructions and tools. To choose one yourself, type @ and pick its name. Open either task card to continue its thread.
3. In the GitHub thread, ask for a detail from the README snapshot already retrieved. Compare the answer with the original tool receipt and check that the tool call count stays the same.
4. Open the weather thread and reply “上海”. Compare each answer with its tool receipt and model usage. Enter a draft and change language. Sign out and sign back in to retrieve both threads.
5. The historical browser-only prototype is separately available at `/demo/` when running from the source checkout.

To try both tools in one reply, start a thread with an Agent version that has **GitHub README** and **Weather** enabled. Ask it to read a public repository, then say “Use the saved README to give me the startup command, and check the temperature in Shanghai.” Check the quoted passage and its source alongside the weather receipt. Asking it to get a fresh copy from GitHub produces a new README receipt. A document-related turn may use a metered model call to choose the source. An unrelated request goes directly to the Agent.

If the source is unclear, answer the question in the same thread. If a second tool fails after the README passage was verified, the thread keeps the passage and source alongside the failure reason. A failed run that reports a missing checkpoint answer also accepts a new message on the same thread.

### Delegate a request to workspace agents

1. Create a GitHub reader with the **GitHub README** tool and a Weather agent with **Current weather**. Create a Project agent, give it instructions to coordinate demo preparation, and select the reader and Weather agent under **Subagents**. Selections refer to existing agents. Changing the selection publishes a new Project agent version. New and existing agents initially have an empty selection.
2. In Router, mention the Project agent and ask “Prepare a demo using the installation instructions in the public pallets/flask README and the current weather at the venue.” The Project agent can choose the configured specialists and assign work to each one. An agent can answer simple requests itself.
3. Open the project thread. **Delegated tasks** shows each assignment, its agent, its status and a link to details. The GitHub reader can finish while Weather waits for the venue city, even with one Worker. Answer “上海” in the Weather question's reply field on the project thread. Other members can see who answered and what they wrote, including after a refresh while Weather is working. The Project agent replies in the original conversation with the installation finding, its README source and the observed weather.
4. Open **Usage by assignment** to inspect each agent's share of the total. The child detail links show its tool receipts and execution log. Thread members see progress and published answers across windows.

## Verification

Use the [manual end-to-end test cases](testcases/README.md) to exercise a change in an isolated workspace. Each guide includes setup, concrete inputs, expected results and the evidence to record.

```sh
uv run pytest tests/ --cov=src/agentos --cov-report=term-missing
uv run mypy --strict src/
uv run ruff check src/ tests/
uv build
```

With Chrome installed, run the isolated browser regressions:

```sh
uv run pytest tests/acceptance_ui.py
uv run python tests/acceptance_retry.py
```

They check partial token counts, live task cards, translated errors, failed routing, late tool receipts, and retrying a submission after its response is lost.

With the API, Worker, valid model key and Chrome available, point the browser acceptance script at a **fresh test workspace**. It creates real tasks and uses the admin password from the environment:

```sh
uv run python tests/acceptance.py http://127.0.0.1:5184
```

With Chrome, uv and a valid model key, run the live checks from the project root. Each starts its own API and Workers on a free local port, with a temporary workspace database, checkpoint directory and plugin environments.

```sh
uv run python tests/acceptance_tool_wheels.py --builtins-only
uv run python tests/acceptance_tool_wheels.py
uv run python tests/acceptance_tool_wheels.py --workspace-delegation
```

The first command waits for the weather Agent to ask for a city, replaces its Worker, completes an independent GitHub task, then replies “上海” in the original thread. It checks the question ID, per-run model receipts and a single Shanghai weather receipt. The second command uploads the example wheel, observes 1/2 then 2/2 Workers ready and sends the same time conversion request to a new version and an older thread. Only the authorized version executes the wheel. A third Worker then installs it and completes a queued task.

The third command creates a Project agent with two selected specialists in the editor. It verifies that one Worker handles a README read while Weather waits, replaces that Worker, answers the city question from the Project thread and reconciles the final summary with the tool receipts and usage totals.

For the live sharing check, start another fresh test workspace with an API and Worker, provision its second account, and set `AGENTOS_PASSWORD` and `AGENTOS_MEMBER_PASSWORD` to the two test passwords. Run `uv run python tests/acceptance_shared_live.py http://127.0.0.1:5184 teammate`. It opens two owner windows and one collaborator window and checks a real Shanghai weather reply.


### Workspace branding

Login, navigation and the favicon use the original Super Agent mark from `src/agentos/static/images/super-agent.svg`. The workspace serves its own assets and uses the system sans-serif stack. The [workspace branding specification](openspec/specs/workspace-branding/spec.md) defines the colour roles, gradients and responsive type sizes implemented in `src/agentos/static/workspace.css`.

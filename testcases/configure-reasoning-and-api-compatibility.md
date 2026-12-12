# Manual End-to-End Test Cases: configure-reasoning-and-api-compatibility

Use a disposable workspace with a signed-in member who can edit Agents. Run the commands from the repository root with the locked dependencies installed. For browser checks, use the test workspace URL and a new Agent with no previously saved policy. For transport checks, the pytest fixtures use a temporary SQLite database and controlled HTTP responses. Record only the selected policy, status and request counts. Exclude credentials and request bodies.

## REA-01 — Configure Agent API compatibility and default reasoning settings

Spec scenario: *Save and retrieve Agent reasoning and API compatibility settings* in **Configure Agent API compatibility and default reasoning settings**.

1. Sign in to the disposable workspace, open **Agents**, select **Create agent**, enter the name **Reasoner** and instructions **Answer directly**, and expand **Model policy**.
2. Confirm **API compatibility** defaults to `OpenAI-compatible` (with `Claude (coming soon)` listed), **Enable reasoning** is unchecked, **Reasoning effort** defaults to `Medium` (offering `Low`, `Medium`, `High`, `Max`, disabled while unchecked), and **History budget** defaults to `0.8`.
3. Check **Enable reasoning**, set **Reasoning effort** to `Low`, and click **Save**.
4. Reload the page and confirm the saved version retains `api_compatibility="openai"`, `reasoning_enabled=true`, and `reasoning_effort="low"`.
5. Edit the same Agent, change the default effort to **Max**, save and reopen. Record the incremented version and selected effort.
6. For *Preserve existing reasoning settings when omitted from an Agent update*, run `uv run pytest -v tests/test_reasoning_policy.py -k rea01`. The isolated API test omits the reasoning fields on PUT, verifies that the previous policy and version survive, then verifies a new version on an explicit effort change.

## REA-02 — Per-turn reasoning effort override in chat composer

Spec scenario: *Per-turn reasoning effort overrides the Agent default* in **Apply Agent reasoning defaults and per-turn overrides during execution**.

1. Open a new thread targeting an Agent with `reasoning_enabled=true` and default `reasoning_effort="medium"`.
2. Confirm the chat composer toolbar displays the **Reasoning effort** selector pre-set to `Medium`.
3. Change the selector to `High` and send a message.
4. Inspect the run’s model request event. Run `uv run pytest -v tests/test_reasoning_policy.py -k rea02` to check the controlled provider payload and confirm `"reasoning_effort": "high"` was sent for that turn while the Agent's default remains `medium`.
5. Repeat on an Agent with `reasoning_enabled=false`; confirm the composer does not display the reasoning effort selector and outgoing payloads omit `reasoning_effort`.

## REA-03 — Provider rejecting `reasoning_effort` falls back cleanly

Spec scenario: *Provider rejecting reasoning_effort falls back cleanly* in **Apply Agent reasoning defaults and per-turn overrides during execution**.

1. Run `uv run pytest -v tests/test_reasoning_policy.py -k fallback`.
2. Confirm that when the mocked OpenAI-compatible provider returns HTTP 400 and 422 in separate runs citing unsupported `reasoning_effort`, the Worker records the failed attempt, retries without `reasoning_effort`, and completes the run cleanly.

## REA-04 — Claude API compatibility reports an explicit error

Spec scenario: *Claude compatibility reports an explicit unsupported error* in **Apply Agent reasoning defaults and per-turn overrides during execution**.

1. Configure an Agent with `api_compatibility="claude"` and enqueue a task (or run `uv run pytest -v tests/test_reasoning_policy.py -k claude`).
2. Confirm the Worker makes zero HTTP requests to the OpenAI endpoint and fails the run with `claude_api_not_supported`.

## REA-05 — Bilingual localization and draft preservation

Spec scenario: *Switch language while adjusting per-turn reasoning effort* in **Localize Agent reasoning settings and per-turn chat reasoning selector**.

1. Open a thread bound to an Agent with `reasoning_enabled=true`.
2. Set the composer's reasoning effort selector to `Low` and type an unsent draft message.
3. Switch the workspace language between English and Simplified Chinese.
4. Confirm the reasoning effort label and options for all four effort levels localize immediately while the `Low` selection and unsent draft are preserved.
5. Record the draft and selected value in both locales. Run `uv run pytest -v tests/acceptance_ui.py -k reasoning_settings_and_bilingual_composer` to repeat the locale switch and verify that a new task sends the selected effort.

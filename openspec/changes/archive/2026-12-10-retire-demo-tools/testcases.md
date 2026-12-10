# Retired demo tools — manual acceptance

## DEMO-01 — Fresh configuration and upgrade

1. Start a fresh disposable API and Worker following `README.md`. Sign in as its owner. Open Agents, select General Agent and inspect its tools. Expect no selected business tools.
2. Open the tool picker. Current weather and GitHub README should be absent. If a remote MCP server is registered, its own tool names should still appear under that server.
3. In the same test workspace run `uv run python tests/acceptance.py http://127.0.0.1:5184` using its configured credentials and port. Record the chat completion and model receipt. The browser test creates a task, so run it against a disposable instance.
4. Run `uv run pytest tests/test_retired_demo_tools.py -q`. Confirm the API rejects both old identifiers, adapter execution is unavailable and upgrading an old version preserves other selections and its conversation.

## DEMO-02 — Designated workspace reset

1. In the designated workspace record the two member accounts, configured MCP servers, skill releases and current Agent and task lists. Keep secret values out of the record.
2. After the operator's one-time reset, refresh Router and Tasks. Expect empty task lists. Open Agents and expect only General Agent. Check its instructions and empty selections.
3. Log in with an existing account or continue an existing session. Open Connections and Skills. Match the existing servers and skill releases to the original list.
4. Check the Worker heartbeat, HTTP response and SQLite foreign-key consistency. Record counts only. Leave this workspace without new test tasks until the operator starts their own test.

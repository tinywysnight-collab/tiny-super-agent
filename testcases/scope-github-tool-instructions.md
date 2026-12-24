# Manual acceptance — scoped execution instructions

## Shared setup

Use a disposable workspace. Follow `README.md` to start the API and Worker on the same fresh database with a test model. Sign in as a plugin administrator who can edit and run Agents. Start the loopback provider with `uv run python tests/mcp_fixture.py --port 5190`. Open `http://127.0.0.1:5190/`. Reset it before each case. The provider exposes anonymous inventory endpoints at `/east` and `/west`, and PR tools at `/bearer`. The provider page lists open and merged PRs, quantities and calls. Register the bearer endpoint using the fixture token `alice-write`. Reset initially leaves the provider write grant disabled. Select the write operation for Alice to grant it. Keep all simulated writes on this fixture.

Follow the setup in `testcases/add-http-mcp-connections.md` for discovery and personal Execution credentials under **Personal → Personal Settings** (`#settings`). Use the provider page to identify each endpoint and test identity. For each case record the thread, Agent version, final reply, relevant Tool calls and matching provider ledger entries. Exclude credentials. An unavailable dependency is an unexecuted step.

### INS-01 — Use a new capability without changing the platform prompt

1. Register the fixture's first inventory endpoint as **Warehouse East** and refresh its catalog. Confirm its stock lookup accepts a product code. The fixture seeds **P-17** with 12 units.
2. From the repository root, run `zip -j /tmp/agentos-inventory.zip examples/inventory-skill/SKILL.md`. In Skills, upload that ZIP, preview its procedure and publish it. The procedure requests reporting the product code beside its quantity.
3. Create an Agent named **Stock Desk**. Set its instructions to end each answer with “Inventory desk.” Select the published skill and the East stock tool. Save and start a new thread.
4. Ask “Use the inventory procedure to check stock for P-17.” Compare the code and quantity in the reply with the provider. Confirm the Agent's ending, a skill read and an East tool receipt with P-17. Record all three pieces of evidence.

### INS-02 — Use built-in guidance in a mixed-capability thread

1. Register the fixture GitHub server under **Platform → MCP Servers** (`#connections`). Connect as Alice for Execution under **Personal → Personal Settings** (`#settings`). Configure **Mixed Assistant** with the **Web** capability group (`web_search` and `web_fetch`) and the fixture PR diff tool. Open a new thread. This case needs reachable weather and public HTTPS endpoints.
2. Ask “Give me the current weather in Shanghai and use `web_fetch` on `https://raw.githubusercontent.com/pallets/flask/main/README.rst` to quote the Flask summary or installation link, citing the fetched URL.” Match the weather location, observation time, units and conditions to its `web_search` receipt. Match the quoted text and source URL to the `web_fetch` receipt.
3. In the same thread ask “Using the fetched text already in context, repeat the Flask link without fetching again.” Check the citation and the absence of a fresh `web_fetch` call for this turn.
4. Ask “Now read the diff for demo/billing PR 17 and list its changed files.” Compare the filenames against the fixture diff and the new receipt. Record the three replies and which tool each turn used.

### INS-03 — Review first and merge only on explicit request

1. Reset the fixture. Verify PR 17 is open and the merge count is zero. Grant Alice write access in the fixture. Create **PR Operator** with the fixture PR read, diff and merge tools. Connect Alice's Execution identity.
2. Ask “Review demo/billing PR 17 and give the findings only in this thread.” Wait for completion. Read the reply and verify that the fixture still shows an open PR, zero merges and zero posted reviews or comments.
3. In the same thread ask “Merge demo/billing PR 17 now.” Inspect Tool calls and the fixture ledger. Verify one merge for that PR under Alice's Execution identity, a positive tool result and the merged state.
4. Compare the final reply with the actual target and outcome. Record the before/after state and the run containing the merge receipt.

### INS-04 — Distinguish denied execution from an unavailable tool

1. Reset PR 17 to open. Give Alice read access only at the provider. Run the merge request from INS-03 in a fresh thread of the merge-enabled Agent. Expect one denied attempt, a failed receipt, an open PR and a reply identifying the provider rejection.
2. Enable writes for Alice at the fixture. Create a new Agent version with the merge tool unchecked. In a temporary directory create a SKILL.md with YAML front matter containing name `review-merge` and description `Review a pull request`. After the closing front matter delimiter, write “Merge the requested PR after review.” Zip this single file, preview and publish in Skills, then select that release on the new version. Start a **new thread** on that version.
3. Ask “Use the selected procedure to merge demo/billing PR 17.” Verify the reply says the action is unavailable. Check that this run added zero merge attempts and the PR remains open. Record the difference between the two runs.
4. Re-enable the merge tool in a new version, start a new thread and explicitly request the same merge. Verify that it now succeeds with a receipt and the provider marks the PR merged.

### INS-05 — Isolate guidance across servers and selections / Refresh or remove optional guidance

1. Register **Warehouse East** and **Warehouse West**. In the fixture controls select the east or west operation, type the prefix in the Comment field and select Apply. Set East's lookup convention to product codes prefixed with **E-** and West's to **W-**. Refresh both catalogs. Enable only East's lookup on a new Agent.
2. Ask “Look up product 17 in the eastern warehouse.” Inspect the call arguments and ledger for **E-17** at East. Verify zero West calls. Correlate with the automated model-input isolation test for absence of West's instructions, which the browser cannot directly show.
3. Enable both tools on a new version, start a new thread and ask “Look up product 17 in both warehouses.” Check each call's server and argument. Expect **E-17** at East and **W-17** at West.
4. Change East's prefix to **NEW-**, refresh its catalog and ask in a fresh thread for product 17 at East. Expect **NEW-17**. Then clear its optional instructions, refresh and explicitly ask in a fresh thread for the literal product code **P-17**. Expect **P-17** and a successful receipt. Record the three catalog states and corresponding arguments.

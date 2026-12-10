# Connections manual acceptance

Use an isolated workspace started according to `README.md`, a plugin administrator, a regular member and a test HTTP MCP server. The controlled catalog and failure cases are reproducible with `pytest tests/acceptance_ui.py -k 'mcp_management or connections_layout or connections_registration'`.

## CON-01 — Register a server

1. Sign in as the plugin administrator. Open Connections. Verify that the registration fields are hidden and locate Add server beside the page title.
2. Open Add server using the keyboard. Check that the name receives focus. Choose Use GitHub settings. Inspect the populated endpoint, OAuth selection and client fields. Cancel, then open registration again.
3. Enter a name, the URL of your test server and its authentication mode. Submit using Register MCP server. Verify that the form closes and a card shows the name, endpoint, authentication, state and tool count. For a signed-in OAuth connection check the account name.
4. Open the separate GitHub Sync connection settings, then close them. Record the server card and the settings dialog.

## CON-02 — See discovery succeed, remain unchanged and fail

1. Register a controlled server offering one tool. Click Discover tools. While the fixture holds the request open, verify that the icon rotates inside the disabled button, its visible label stays in place, and the result area is empty. Release the request and verify that the button returns to its idle state. Verify one tool total and one addition.
2. Refresh again. Expect one tool total, zero additions and zero removals. Replace the offered tool with a different one and refresh. Expect one addition and one removal.
3. Configure the fixture to fail discovery. Verify an error appears on that server and the previous count is retained. Restore the fixture and retry. Check that success replaces the error. Record the outcomes.

## CON-03 — Check phone and member access

1. Set the viewport to 390 CSS pixels wide. Switch the workspace language to Simplified Chinese and open Connections. Verify card fields, registration and discovery controls fit within the viewport. Open the form and choose the GitHub preset. Verify the client ID, client secret, callback address, bearer token option and registration button use the selected language.
2. Sign in as a regular workspace member. Open Connections and check the server details, personal connection action and GitHub Sync entry. Verify that registration and discovery actions are absent.

## CON-04 — Continue an unsaved registration

1. As an administrator, open Connections and choose Add server. Apply the GitHub preset. Enter a distinctive name, a test client ID and a dummy client secret.
2. Switch between English and Simplified Chinese. Check that the form stays open, the submit label changes language, the name and client ID survive, the GitHub checkbox stays selected and the OAuth fields remain enabled.
3. Click Discover tools on another registered server. Wait for success and inspect the same form again. Verify the dummy secret remains masked and the values survive the refresh.
4. Cancel, reopen Add server and confirm the name and secret are empty. Repeat after leaving and returning to Connections. Record the outcomes without capturing secrets.

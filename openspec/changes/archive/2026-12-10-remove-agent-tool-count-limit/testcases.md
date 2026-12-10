# Agent tool selection

Use a test workspace and a member account that can create Agents. Have an administrator refresh a connected MCP server exposing at least 46 tools. Record the names of 46 available tools before starting.

## TC-01 — Create with more than sixteen tools

1. Sign in, open Agents, and start creating an Agent.
2. Enter “Catalog Assistant” as its name and “Help with the selected tools.” as its instructions. Leave the model at its default.
3. Select the 46 recorded tools and save the Agent.
4. Return to the Agents list, reopen Catalog Assistant for editing, and compare the checked tools with the original list.

Expect the Agent to save successfully and all 46 selections to persist. Record the displayed Agent version and the checked tool names.

## TC-02 — Edit a large selection

1. Open the Agent from TC-01 for editing. Keep the first 17 recorded tools checked and clear the remaining 29.
2. Save, navigate back to the Agents list, and reopen Catalog Assistant for editing.
3. Compare the checked tools with the 17 recorded names and confirm the other 29 are unchecked.

Expect the new version to contain exactly the 17 retained tools. Record its version and the checked names.

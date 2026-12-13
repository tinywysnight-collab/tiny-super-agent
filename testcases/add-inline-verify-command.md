# Manual acceptance for the inline verification command

## Shared setup

Follow `README.md` to run an isolated native API and Worker on a fresh database with a controlled provider. Sign in as an owner, prepare a nonmember, and create two Agents and a saved workflow called "Totals" with one reviewer and one verifier. Enable workflow routing. Inspect sanitized request bodies at the test provider. Use the normal English and Simplified Chinese interfaces.

For a repeatable isolated run, use `uv run pytest -q tests/test_task_criteria.py tests/test_workflow_routing.py tests/test_workflow_definitions.py tests/test_review_workflow.py` and `uv run pytest -q tests/acceptance_ui.py -k 'inline_verify or workflow or router_mention or mention_rows or agent_rename'`. These use fresh SQLite databases and controlled model responses. The workflow tests include named and manual launches, native grading for each slot and a simulated definition created by the previous release.

## VC-01 Launch and recover a verified task

**Prerequisites and roles** Owner, General Agent and a provider returning the answer seven and a passing grade.

1. In a new task select the Agent. Type "Add three and four." On another line enter `/verify Give the numeric result.` Send both lines together.
2. Inspect the request, execution log and task. Ask a clarification on a separate run and reply with an ordinary answer.
3. Replay an API submission with the same request ID and body. Change only the standard and retry with that ID. Request the task as the nonmember.

**Expected results and evidence** Record a clean task body, the read-only standard and the grading trigger. The grader receives the standard. Clarification keeps it. An identical replay returns the same task, changed criteria return 409 and access is denied to the nonmember.

## VC-02 Run a workflow with per-launch checks

**Prerequisites and roles** Owner and a member with access to Totals. Use a controlled provider for all slots.

1. Launch a manual workflow with "Add three and four." and a separate `/verify Return the sum.` line. Check the reviewer and verifier.
2. Repeat using the picker and `/workflow Totals Add three and four.` with the command on its own line. Replay the same request, then change only the standard.
3. Run without a command and check the automatic grading policy. Inspect the saved definition.
4. Send a separate `verification_criteria` property to the task and manual launch endpoints, and in the configuration of a definition. Check rejection before dispatch.
5. For a migration test use the disposable previous-release setup in `tests/test_workflow_definitions.py`, case `test_replace_legacy_checks_without_rewriting_the_saved_revision`. Retain the original revision, name, description, type, nodes and instructions. As administrator, submit a PUT to `/api/workflows/definitions/{id}` with the original revision and configuration omitting just the retired field. Read the new revision and compare every remaining field. Check the old revision in the isolated database. Run the new revision without the command.

**Expected results and evidence** Record clean input and common criteria for the reviewers and verifier. Launch standards never change a saved definition. Replays preserve identity and changes conflict. Workflows still grade without a directive. The retired input property is rejected. The administrator can publish the next revision with the same ordered nodes, roles and instructions. The original revision remains unchanged. Its old standard does not enter new tasks. Record both revision numbers and the comparison without retaining private instructions.

## VC-03 Distinguish directives from task content

**Prerequisites and roles** Owner with a fresh composer and the disposable API.

1. Submit a task with an inline mention of `/verify`, a path `/verify/data`, a quoted line and a fenced example containing a command. Confirm these remain literal.
2. Submit a valid command before and after a task in separate attempts. Try an empty command, a command without a task and two command lines in one message.
3. Send 10,000 task characters and a separate command with 1,000 standard characters. Then exceed each limit by one independently.

**Expected results and evidence** Only the dedicated command outside examples is extracted. The boundary request is accepted. Invalid requests produce a validation error, retain the draft and queue no work. Record status codes and task counts.

## VC-04 Insert the command in either composer

**Prerequisites and roles** Owner in a desktop and narrow browser. Use a fresh ordinary task and the manual workflow composer.

1. Enter the task and select an Agent or workflow. Activate the command insertion control. Complete the new line with "Give the numeric result."
2. Change language, resize the workflow and inspect the draft and selections. Check that editing a saved workflow cannot persist the launch standard.
3. Submit a blank standard. Correct it and retry. Simulate a lost response by intercepting the first POST in the isolated browser, then send the unchanged request again.
4. Inspect the task and its criteria after reload.

**Expected results and evidence** A separate command line is available in both languages without a standalone criteria box. Text and selection survive changes and errors. The payload carries the whole message and the retry keeps the request ID. Record sanitized payload keys, localized errors and the visible standard.

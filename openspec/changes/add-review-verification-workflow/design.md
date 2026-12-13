# Design

## Context

Ordinary delegation creates durable child tasks and accepts one outcome per position. The final transaction enqueues parent synthesis. That path normally resumes an interrupted Agent graph which has already called a delegation tool.

## Goals / Non-Goals

Give a member a manual, inspectable parallel review with a single verifier, using one or more existing Agents. Arbitrary graphs, saved templates, PR triggers, publication and merge controls are outside this version.

## Decisions

- Accept a nonempty ordered list of parallel Agent IDs, the all-results join and a verifier ID. At submission bind the verifier to a fresh parent task and dispatch one child per slot in the same transaction. A durable workflow marker distinguishes this batch from model-requested delegation. Preserve author and request identity for replay.
- Use existing queue dependencies as the scheduler. A second persistent graph around the queue would require reconciling two independent commits. Each executing Agent keeps its own Deep Agents and LangGraph context. Ordinary delegation remains model-directed.
- Start the verifier with the original input and a labeled collection of final answers, independent of the reviewers' histories. Drop nested workspace delegation and filter external tools to active read-only MCP grants. Preserve the original question and checkpoint mechanism for continuations.
- Start with three slots and let members add or remove slots before submission. Read the slot count from the workflow's own batch and status from the accepted children and verification run. Let users open existing child detail views from the diagram. Surface incomplete inputs as a failure and keep completed sibling results.

## Risks / Trade-offs

- Concurrent execution depends on available Workers. With one slot the same plan runs sequentially.
- An Agent may lack evidence. Request explicit limitations and distinguish execution status from factual confirmation. The workflow does not guarantee verdict accuracy.
- Version one depends on the member supplying the target and, when needed, an immutable revision. It does not poll for subsequent revisions.

## Node instructions and reports

Accept either an Agent ID or a node with an Agent ID and optional instructions. Store nonempty additions with the launched task in the dispatch transaction. Compare ordered assignments and text on replay. Apply the snapshot only when the claim belongs to that workflow role. Keep Agent definitions, member input and tool grants unchanged. Display snapshots to authorized thread readers. Render assistant Markdown from the stored source in the browser with a bundled parser, restricted links and disabled HTML and images.

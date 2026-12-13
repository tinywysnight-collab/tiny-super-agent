# review-workflows Specification

## Purpose

Members can run independent reviews in one workspace thread and see when the verification stage starts.

## Requirements

### Requirement: Run independent reviews before one verification

The workspace SHALL accept one request, one or more parallel reviewer slots and one verifier. Each slot SHALL bind an accessible Agent version and receive its own task context. Only the selected Agent's read-only MCP tools MAY collect external evidence. The platform SHALL retain one top-level thread and preserve assignment access and usage accounting.

#### Scenario: Start a review with repeated Agents

- **WHEN** a member assigns the same Agent to three slots and starts the workflow
- **THEN** three distinct assignments are eligible for execution together and each sees the original input without the other reports
- **AND** replaying the same submission returns the original workflow while a conflicting or invalid submission creates no tasks

#### Scenario: Join once after a pause or Worker replacement

- **WHEN** one reviewer needs input while the others complete and a replacement Worker handles the reply
- **THEN** verification stays pending until the last result is accepted and starts only once
- **AND** the verifier receives the original input and all final reports in slot order as untrusted data, with instructions to consolidate duplicate findings, seek counterevidence and distinguish confirmed, rejected and uncertain claims in one report

#### Scenario: Incomplete reviews

- **WHEN** a review fails or returns an empty report
- **THEN** the workflow preserves available results, identifies the failed slot and does not present a successful verification

### Requirement: Show workflow dependencies and progress

The workspace SHALL display the selected parallel slots, their join and the verifier before launch and in the running thread in English and Simplified Chinese.

#### Scenario: Follow a review from the workspace

- **WHEN** the member switches language while composing, launches the review and reloads the thread
- **THEN** the draft and selections survive the language switch, and the thread shows the assignments, their current statuses, the join and the verification state
- **AND** members can inspect the individual assignments and final answer, while a non-member cannot open those threads

#### Scenario: Adjust the reviewer count before submission

- **WHEN** a member opens a new form and adjusts its initial three reviewer slots
- **THEN** they can keep one or more slots, preserve the remaining selections and request, and see the resulting plan before launch
- **AND** each submission retains its own slot count and waits for every report before starting one verifier

### Requirement: Scope optional instructions to workflow nodes

A member MAY add instructions to each reviewer and verifier. The system SHALL snapshot each node independently, apply it on resumed execution and preserve the original Agent version, tool scope and request. Omitted instructions SHALL retain existing behavior.

#### Scenario: Give repeated Agents different instructions

- **WHEN** a member uses one Agent for multiple nodes and sets different instructions
- **THEN** each node receives only its own additional instructions and keeps them after Worker replacement
- **AND** the draft survives count and locale changes, authorized members can inspect snapshots, and conflicting request replays are rejected

### Requirement: Display formatted assistant reports

The workspace SHALL render Markdown in assistant replies and child results while retaining original message text, ignoring raw HTML and avoiding automatic remote image requests.

#### Scenario: Read formatted review reports

- **WHEN** a member opens a report containing headings, lists, tables, code and links
- **THEN** it stays readable on desktop and narrow screens with safe HTTP links and inert untrusted markup
- **AND** user messages and external comments retain their existing presentation

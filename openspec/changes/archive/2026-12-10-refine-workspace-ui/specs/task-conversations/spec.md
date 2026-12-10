## MODIFIED Requirements

### Requirement: Reconcile task status and usage

The task list and thread MUST show status and usage. The thread exposes tool records and input and output token totals by model. Usage accumulates from actual call reports.

#### Scenario: Multiple runs and duplicate or incomplete reports

- **WHEN** a thread spans multiple runs and some call reports arrive more than once or have missing fields
- **THEN** each call counts once. Available counts appear as numbers without a partial-report label. Missing values display an em dash. Reported zeros remain numeric. Waiting and refreshing preserve the counts.

### Requirement: Workspace call metering and cost

The platform MUST display model request counts, deduplicated receipts received, priceable receipt counts, tool call counts aggregated by task, input and output tokens, and estimated USD cost for tasks visible to the current account in the workspace, by task and by model. The estimate must show its basis and be distinguishable from the subscription bill. The interface displays an em dash for a cost without a known amount. Mixed results show how many calls the estimate covers.

#### Scenario: Model timeout, retry and historical metering

- **WHEN** a model request receives no valid receipt and a subsequent retry receives one, or the user inspects a historical task that predates request logging
- **THEN** the two recorded requests and one receipt are counted separately. Pricing uses reported usage and known rates. Users can identify these counts in workspace, task and model details. An absent historical request count appears as an em dash, distinct from a known zero.

#### Scenario: Only some requests report usage after a retry in the same thread

- **WHEN** the first model request times out and the retry's receipt reports 11 input tokens and 2 output tokens
- **THEN** the task list, task thread and workspace totals include the 13 known tokens contributed by this task without a partial-report label. They show an em dash when no token counts are known. Each receipt covers only requests in its own run.

#### Scenario: Historical receipts and cache discounts

- **WHEN** the workspace has receipts with configured connection rates, receipts from a model with unknown pricing, and some calls that report cache hits
- **THEN** each deduplicated receipt counts once. Known cached input uses the cached rate. Receipts without cache details use any configured ordinary input rate for the estimate. Receipts predating rate attribution remain unpriced. Calls with unknown rates are excluded from the priced subtotal.

#### Scenario: Look up weather for multiple cities in one message

- **WHEN** the user asks for the weather in Shanghai and New York and the model requests two calls to the authorized weather tool in the same turn
- **THEN** the Worker executes both calls, saves two receipts and returns the results together to the model with their respective call IDs. The reply appears in the original thread. Each tool call counts separately and the model response counts once.

#### Scenario: Inspect cache coverage and historical costs

- **WHEN** a thread contains calls made across a rate change and some receipts omit cache counts
- **THEN** each receipt uses its original bound connection rates. Workspace, thread and per-model totals expose known cache-hit and cache-miss input tokens without partial-report captions. Missing data is distinct from reported zero. Cost labels identify estimates and use provider-neutral text in both languages.

## ADDED Requirements

### Requirement: Follow web addresses from conversation text
The workspace SHALL render explicit HTTP and HTTPS addresses in displayed member and Agent text as accessible links. It SHALL preserve the surrounding text, punctuation, keyboard access and the original message. Each external link SHALL safely open the intended destination. User-provided markup and non-web schemes SHALL remain inert.

#### Scenario: Open a URL from a task conversation

- **WHEN** a member reads a prompt, an assistant response, a synchronized comment or a delegated result containing a web address
- **THEN** the displayed URL is actionable, surrounding punctuation stays outside its destination, and original content remains safely escaped

#### Scenario: Inspect a connected server or summary

- **WHEN** a member views a connection endpoint or expands text with a web address
- **THEN** an HTTP or HTTPS URL remains reachable by keyboard and an unsafe scheme cannot create an executable link

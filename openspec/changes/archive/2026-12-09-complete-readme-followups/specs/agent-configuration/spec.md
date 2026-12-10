## ADDED Requirements

### Requirement: Recover README source decisions and deliver verified partial results

The Agent SHALL keep normal conversation available when the optional README source decision is unavailable. It SHALL keep verified document evidence visible when an independent requested tool cannot provide its result.

#### Scenario: An unrelated task in a repository thread

- **WHEN** a member sends a standalone unrelated request in a thread that previously read a repository
- **THEN** the normal Agent handles the request without a dedicated README planning charge or another GitHub read
- **AND** if a potentially document-related request is classified as ordinary, its normal tool permissions and completed reply are preserved and all actual requests are metered

#### Scenario: Malformed source decision

- **WHEN** the optional planner returns invalid JSON or an incompatible source or tool selection
- **THEN** the original request can continue through the authorized Agent path or an actionable clarification in the same thread
- **AND** choosing the saved README by button or by an unambiguous typed reply resumes the original request with its existing document and tool scope, without another source question or GitHub read
- **AND** a reply that leaves the source undecided keeps the source question open
- **AND** the user is never told that an old snapshot was freshly retrieved, and unrecognized tools receive no authorization

#### Scenario: Ordinary model chat is available but JSON response mode is rejected

- **WHEN** a compatible provider rejects a work-planning JSON response format but accepts ordinary chat completions
- **THEN** the Agent can use its ordinary chat format to resolve the request or ask for clarification
- **AND** the rejected request is counted separately from any successful model receipt

#### Scenario: The independent part cannot be verified

- **WHEN** the README part has a verified passage and source, but the required other tool failed or the Agent returns a final answer without the required evidence
- **THEN** the member sees the verified passage and source and an indication that the other requested result is unavailable in the same thread
- **AND** when one city has a measured temperature and another has only location choices, the reply retains the verified reading, identifies the unresolved city, and reports no temperature for that city until its location and forecast are established
- **AND** a reading for one requested city cannot support a temperature for another city that was never looked up, and a location chosen by the Agent alone does not settle a location question for the member
- **AND** the run remains visibly incomplete or failed with a safe diagnostic, without delivering an unverified result or charging for an unexecuted tool

## ADDED Requirements

### Requirement: Separate verification context headroom from generation limits

The Worker SHALL omit platform-defined fixed generation limits on all native grading, inspection, revision and recheck requests. It SHALL retain the existing minimum context headroom for generation without representing that headroom as an output ceiling. This supersedes the fixed 2,048-token generation allowance in the design of `share-agent-context-guidance`.

#### Scenario: Send inspections and corrections without an imposed completion cap

- **WHEN** a new or resumed task makes an inspection, verdict, tool-free revision, authorized replacement or recheck
- **THEN** neither streaming nor buffered requests set a fixed output maximum
- **AND** complete responses above the former threshold remain eligible under the usual schema, evidence, access, budget and delivery rules

#### Scenario: Advise about known constraints only at the request tail

- **WHEN** an admitted native evaluation or correction request is prepared
- **THEN** only the transient tail carries the stage, usable steps, remaining input, applicable shared balance, remaining time, known stream or buffered request timeouts and estimated context space
- **AND** no unknown provider output limit is invented, and the stable prefix, evidence and persisted history remain unchanged
- **AND** the request still needs sufficient context including the existing generation reserve, remaining time and cumulative input

#### Scenario: Keep the authorized draft on a provider length stop

- **WHEN** the provider reports a length stop despite the absence of a platform generation cap
- **THEN** keep the authorized original draft unverified and identify the affected stage and output truncation without attributing an unknown ceiling to the provider
- **AND** retain valid reported usage, suppress incomplete actions and private corrections, and grant no extra retry solely because of truncation

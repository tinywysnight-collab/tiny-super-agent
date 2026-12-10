## ADDED Requirements

### Requirement: Select README evidence for its part of a follow-up

The Agent SHALL honor the requested README version and independently handle other requested work with the tools enabled on its bound version. The response SHALL identify the document source and use verified passages for documented commands.

#### Scenario: Refresh takes precedence over a restriction to README sources

- **WHEN** a thread has a saved README and the user writes “Only use the README, but first get a fresh copy from GitHub” or asks for the same in Chinese
- **THEN** the Worker reads the selected repository once, cites the newly returned README and uses the new instructions in the answer
- **AND** a failed refresh is visible as a failed read and cannot produce a successful answer from the older copy

#### Scenario: Refresh a known repository after a failed read

- **WHEN** an earlier read in the same thread did not yield usable evidence and the user asks to get a fresh copy of the identified repository's README
- **THEN** the Worker reads that repository and bases its answer on the new receipt

#### Scenario: Reuse a saved README and look up weather together

- **WHEN** an Agent with both tools receives “Use the saved README to tell me how to start it, and check the weather in Shanghai” in a thread with an identified repository
- **THEN** the completed response in that thread contains the verified startup passage and source together with the weather result from an actual authorized call
- **AND** the Worker records the weather receipt and all model calls for the run, and uses the saved README without another GitHub call

#### Scenario: Weather needs a clarification before the complete answer

- **WHEN** the README portion has been verified and the Agent asks which city to look up
- **THEN** answering the question resumes the same thread and delivers the verified passage and the observed weather together, without another GitHub read

#### Scenario: A refresh accompanies another tool request

- **WHEN** the user asks for a fresh README and another enabled tool's result together
- **THEN** the Worker records one accepted README refresh and the other tool's execution, and delivers both results on the original thread

### Requirement: Count a forecast once per resolved location in a run

The platform SHALL reuse an accepted same-run forecast for another city spelling that resolves to the same provider location, including when the built-in tool dispatcher is wrapped for instrumentation.

#### Scenario: Equivalent city names use one forecast

- **WHEN** the Agent requests Shanghai using both its English and Simplified Chinese names in the same run and both names resolve to the same location ID
- **THEN** it receives the same observation twice, and the run records one actual forecast and one weather receipt
- **AND** a request for a different location or an explicit weather update in a subsequent run obtains its own forecast and receipt

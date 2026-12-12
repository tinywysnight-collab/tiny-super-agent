## ADDED Requirements

### Requirement: Mixed tool batches finish with ordered receipts
The Worker SHALL apply receipt ordering to every tool call in the parent model turn, including calls completed directly by filesystem middleware. Independent reads MAY execute concurrently. Each completed read SHALL produce one receipt under its original call ID in declaration order. A failed or cancelled call SHALL release its place without allowing later receipts to overtake earlier unfinished calls.

#### Scenario: Two history reads followed by a saved-result read
- **WHEN** one model turn requests two distinct transcript reads followed by a read of saved tool output
- **THEN** the next model turn receives all three results in declaration order and can deliver its answer in the same run
- **AND** the thread records exactly one receipt for each read in that order

#### Scenario: Independent reads overlap and one fails
- **WHEN** several independent reads overlap and one handler returns an error
- **THEN** the remaining reads finish, their receipts retain declaration order, and the model can respond with the available evidence

#### Scenario: A waiting sibling is cancelled
- **WHEN** the middle call is cancelled while an earlier call is unfinished
- **THEN** the surviving later call can commit its receipt after the earlier call finishes and batch state is released

#### Scenario: Direct local readers share the ordered receipt queue

- **WHEN** the parent mixes file windows, structured queries, child evidence or Skill reads in a tool batch
- **THEN** every finished read has exactly one success or failure receipt in declaration order before the next model turn
- **AND** local lookups do not consume external dispatch slots

#### Scenario: Resume a declined delegation in the middle of a tool turn

- **WHEN** the first tool has finished, a later delegation interrupts and the parent must continue after the delegation is declined
- **THEN** the resumed batch waits only for interrupted calls that will execute again
- **AND** completed siblings are neither repeated nor awaited again and the next model turn sees every result once in declaration order

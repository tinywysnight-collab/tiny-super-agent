# Design

## Context

The main Agent already receives a bounded map of optional receipt hints. This map is built from accepted business receipts and observed saved-file windows on the same run. The previous candidate lost these positions. The native grader could already read the original evidence or resolve explicit ranges. A strict answer may not contain any extra field.

## Decisions

1. Persist only deduplicated positions from the existing main Agent hint map in private candidate metadata. Keep the map bounded to eight, preserve scope resets, and remove the private field before delivery. Do not parse notes, infer positions from prose, copy a transcript, expose another Agent's files or change the system prefix.
2. Keep complete inline evidence and explicit citations on their current paths. For a large uncited snapshot, resolve recent positions against the same decoded segments as exact citations. Use the existing one-based line and character bounds. Skip unresolvable or overlapping hints. A delivered passage is an observation, not proof of a claim.
3. Use Deep Agents RubricMiddleware message preparation for bounded tool observations before the answer. Keep the full request, answer and child reports. Reserve room for the native schema, rubric and response, prefer complete ranges that fit, and keep the existing transport admission authoritative for context and input balances. Keep the SDK's 30-message and 4,000-character bounds. File navigation remains available through the existing grader state and middleware.
4. Credit automatic evidence only after delivery of the validated transcript. Reuse delivered passages in tool-free correction and resolve positions afresh on recheck or recovery. Count automatic ranges separately from citations. Retain only numeric counts in diagnostics and localize them.
5. Compare requests and cost with and without the saved positions in a controlled task. Record a separate matched live run. Model variability and the earlier revision timeout prevent a causal speed claim from two live samples.

## Risks

Recent reads can miss the most important claim or reflect only one side. Encourage precise references when possible and require the same independent search for contrary evidence. Omit optional ranges when space is tight. Never repeat business operations to fill gaps. Recovery of a legacy candidate uses the existing evidence path. No data migration is needed.

# Design

## Context

Each claimed run has a lease. The store already checks it when publishing a terminal result and associates accepted tool receipts with the run. README follow-ups currently replace the normal model call with a quote extractor for the whole turn. Weather dispatch inspects the identity of a bound method to decide whether it can compare provider locations.

## Goals

Keep the decisions about executing a run, selecting a document version and identifying a weather location at the boundaries that own their evidence.

## Decisions

1. Catch ordinary execution exceptions around the claimed run. Use the store's lease-checked terminal write with a stable reason and preserve specific existing provider codes. Let cancellation propagate for normal lease recovery. Check for a matching non-null question ID before starting provider work.
2. For an eligible follow-up with a known repository, obtain a structured, metered decision about the README source and any independent request. Distinguish a request to use an existing document, refresh it, or continue normally. This handles English and Chinese paraphrases and separates a source restriction from freshness. Keep repository selection, enabled-tool checks and refresh receipts under Worker control.
3. Verify quoted passages against the selected document. Give independent work access to the bound tools through the normal graph, keeping the document evidence and the rest of the answer together in the thread. Handle a failed requested refresh explicitly. Meter all actual requests, including the source decision.
4. Pass the built-in weather capability explicitly when constructing the Worker. Compare equivalent provider location IDs against accepted observations from this run. Callable wrappers can then forward the same capability. Tool authorization and receipt accounting stay at the existing dispatch boundary.

## Risks and trade-offs

- Deciding source intent adds a model request for eligible follow-ups. Its request, usage and failure belong to the same run as the answer.
- Process cancellation during an in-flight operation is recoverable through the existing lease. The regression tests exercise cancellation separately from a failed execution.
- No data migration is needed. Existing checkpoints, weather observations and GitHub receipts supply the inputs for these changes.

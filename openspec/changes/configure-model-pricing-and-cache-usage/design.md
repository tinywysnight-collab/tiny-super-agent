## Context

The Worker already binds a connection revision to each execution stage. Each stage records its own receipts and provider-reported cache counts.

## Goals / Non-Goals

Store optional connection-specific prices, preserve historical estimates when rates change, and present cache counts independently of estimates. Billing reconciliation, automatic price discovery, and separate cache-write fees are outside this change.

## Decisions

Store nullable USD-per-million rates on immutable connection revisions. Record the executing revision on each new receipt. Price the nonzero token categories using that revision even if the returned model name differs. An omitted cache split uses ordinary input for estimation, while the cache statistics stay unknown. An omitted rate for a positive quantity leaves that receipt unpriced. Rates can be cleared explicitly.

## Risks / Trade-offs

A historical receipt without a price binding has no verifiable configured rate. Keep its tokens and leave its cost unpriced. Estimates exclude charges such as separately billed cache writes.

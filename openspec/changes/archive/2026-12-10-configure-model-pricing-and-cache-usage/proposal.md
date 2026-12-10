## Why

Administrators use connections with different prices, including local models. A global model-name lookup cannot estimate the cost of those connections or explain the cached portion of input.

## What Changes

- Configure three optional USD rates per million tokens on a model connection.
- Attribute estimates to the connection revision used by each request and show cache usage coverage.
- Remove provider-specific prices and links from the live product.

## Capabilities

### Modified Capabilities

- `model-connections` adds optional rates to the administration form.
- `task-conversations` estimates costs from bound rates and reports cache hits and misses.

## Impact

Connection storage, receipt attribution, usage aggregation, both interface languages and manual acceptance.

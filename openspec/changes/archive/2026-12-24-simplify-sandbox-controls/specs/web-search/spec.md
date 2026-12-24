# Spec Delta

## ADDED Requirements

### Requirement: Resolve public web destinations under Worker control

The Worker SHALL use system DNS by default and allow an operator to select a fixed authenticated DNS-over-HTTPS service for direct search, weather and page requests. Every direct connection MUST retain the public-address policy. Tool arguments MUST NOT select a resolver. Resolver failures MUST NOT trigger a less restrictive retry.

#### Scenario: Explain a synthetic DNS refusal
- **WHEN** a direct search, weather lookup or page fetch receives a nonpublic DNS answer, including a synthetic address in the benchmarking range or its IPv4-mapped form
- **THEN** the Worker refuses the entire result before target contact, with no automatic external DNS lookup. Search retains `search_unavailable` and fetch retains `fetch_destination_denied`. Both receipts include the safe reason `dns_non_public`.
- **AND** the localized explanation identifies the Web tool and recommends checking Worker DNS. It never identifies a specific tunnel product from an address alone. A model failure, a port restriction or an upstream HTTP error does not receive this reason.

#### Scenario: Retrieve public information on a synthetic DNS network
- **WHEN** an operator opts in to encrypted DNS, the system resolver returns synthetic addresses and the selected resolver returns only valid public addresses for the requested destinations
- **THEN** an authorized Agent can retrieve sourced Beijing weather, search for public documentation and read a public HTML page with separate receipts, original host identity and existing content limits. No sandbox grant or startup is required.
- **AND** only validated public hostname lookups and fixed DNS protocol parameters go to the resolver. No caller URL path, search text, city parameter, credentials, cookies or conversation is forwarded as lookup metadata.

#### Scenario: Reject unsafe results and recover from resolver faults
- **WHEN** either address family contains a forbidden answer, a redirect leads to a restricted destination, or the encrypted lookup fails validation, times out or is incomplete
- **THEN** the affected destination receives no request. There is no fallback to another resolver or proxy. A valid empty family is allowed when the other is complete and public. Empty results in both families cause a lookup failure.
- **AND** a DNS timeout retains `fetch_timeout` or `search_timeout`. Other DNS service failures use `fetch_network_error` or `search_unavailable`. Both persist `reason=dns_lookup_failed`. Prohibited DNS addresses persist `reason=dns_non_public`. Reopening the receipt preserves only a recognized reason for the matching tool and error.
- **AND** DNS service failure is distinguishable from policy refusal and provider failure without exposing addresses, raw errors or query contents. A later valid lookup can succeed within its own budget.

#### Scenario: Preserve independent network policies
- **WHEN** an operator configures a search proxy and encrypted web DNS together, or an Agent tries to supply transport options
- **THEN** the explicit proxy continues to govern search and weather only. Fetch keeps its own direct validated path. Invalid overrides cause no network call. Cluster names ending in `.svc` or `.cluster.local` are refused before external resolution, including redirects or alias follow-ups. The setting never redirects model, plugin, cluster, offline clock or sandbox traffic.
- **AND** changing the single `web` capability group changes both Web tools together for new versions. Existing pinned threads keep their tools and the `conversation` group still governs `current_time`.

# Spec Delta

## ADDED Requirements

### Requirement: Expose standards-compliant Prometheus, OpenMetrics, and OTLP exports

`GET /metrics` SHALL render workspace operational gauges through a standards-compliant metrics registry supporting both Prometheus `0.0.4` and OpenMetrics `1.0.0` content negotiation with escaped low-cardinality labels, and configured `AGENTOS_OTEL_LOG_DIR` trace/log files SHALL emit normalized OTLP resource and attribute envelopes with bounded file rotation without blocking the event loop on manual file-lock management.

#### Scenario: Scrape negotiated metrics and rotate OTLP JSONL exports cleanly

- **WHEN** a monitoring client scrapes `GET /metrics` with default `Accept` headers and with `application/openmetrics-text; version=1.0.0`, while concurrent runs emit spans and logs under a small `AGENTOS_OTEL_LOG_MAX_BYTES` cap
- **THEN** both scrapes return valid exposition output carrying identical `agentos_*` gauge families and `# EOF` termination for OpenMetrics, and `<dir>/traces.jsonl*` and `<dir>/logs.jsonl*` rotate within `AGENTOS_OTEL_LOG_BACKUPS` with redacted OTLP JSON records.

# Design

## Context

The Worker has a validated web resolver but the local tunnel synthesizes DNS answers. General profiles use an independent sandbox provider. The support chart currently admits an external proxy by selector but does not provision one. Discovery omits its configuration state. The public page reader previously rejected JSON even when the destination was reachable. A separate sandbox aside in the thread inherited the account menu’s absolute positioning and covered other content.

## Goals / Non-Goals

Enable both local paths with explicit operator overrides. Retain current default-deny policies, package endpoints, credentials, projects and existing version pins. Do not switch host DNS, intercept TLS or add per-Agent DNS choices.

## Decisions

1. Advertise only a boolean in profile discovery, derived from sandbox enablement and a nonblank HTTPS proxy setting. Use the same test on creation. Leave the option visible but disabled with an actionable translated hint when unavailable. Treat missing discovery data conservatively. This represents configuration, without implying a live health check.
2. Retain the operator-provided proxy option. With explicit opt-in and a public GitHub IPv4 pin, run a separate non-root Squid in the package namespace. Allow TCP 3128 from approved execution Pods only. Deny all except CONNECT to exactly github.com on 443. Use a verified deployment-time address in a Squid hosts file and a matching single-address egress rule. This limits the network even when cluster DNS synthesizes addresses. Use a numeric ClusterIP in the application setting so sandbox DNS remains closed. Do not share the package PVC.
3. Reuse the existing Worker-only google_doh selection for public search and weather in the local operator overlay. Keep chart defaults. Exercise controlled commands through the deployed Worker adapter in new, disposable provider sessions. Test package isolation independently of a successful tunnel. Do not change existing Agent pins.
4. Advertise the exact application/json type in the fixed Accept header. Decode UTF-8 and validate the complete document with the standard library after checking the existing 1 MiB wire and decoded limits. Preserve original text including numeric spelling and Unicode separators. Report clipping beyond 24,000 characters. Treat the text as untrusted. Reject invalid bytes, malformed syntax, nonstandard constants and decoder recursion errors without retaining response content in diagnostics. Require a complete single compressed stream for JSON so a missing trailer or additional gzip member cannot leave an apparently complete prefix. This replaces the historical SC-10 JSON rejection example. Unsupported binary content is still refused. Keep weather search unchanged.
5. Use a native details section in the right inspector between Thread members and Task threads. Start closed and reuse the existing per-view redraw state and keyboard support. Keep the heading localized, the project count visible, and the nested file, recovery and confirmation actions inside the section. On phones the Task threads button reveals the same panels. When open, the inspector provides one scrollable area and controls wrap within the column. No change to assignment or authorization follows from toggling a heading.

## Risks / Trade-offs

- GitHub address rotation → Resolve with verified encrypted DNS, validate the address, refresh the pin and rerun the clone probe on rotation. Fail closed on stale or unreachable pins.
- CONNECT limits host and port, not repository paths or read versus write operations → Grant only on explicit profile selection and keep Git TLS checks enabled.
- External DNS sees requested public hostnames → Document the deployment choice and rollback.
- A JSON prefix may be incomplete → Flag truncation and recommend requesting fewer fields.
- Nested project actions on small screens → Verify phone access, width, draft continuity and independent section toggles with the controlled provider.

## Migration Plan

Validate render changes. Deploy the support release and check its endpoint before upgrading the dev application with the existing overrides plus the two new options. Verify API readiness, all Workers and sandbox probes. On rollback restore the application values first and then remove the additional support resources. The Worker and browser changes use a new application image and versioned static assets. Restore the earlier image to roll them back. No data migration.

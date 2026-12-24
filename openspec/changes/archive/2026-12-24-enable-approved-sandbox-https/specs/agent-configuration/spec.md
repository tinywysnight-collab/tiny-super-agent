# Spec Delta

## ADDED Requirements

### Requirement: Explain approved HTTPS availability before profile creation

The service SHALL report approved HTTPS configuration as a boolean without exposing the proxy endpoint. The administrator interface MUST disable unsupported approved HTTPS selection and explain the missing configuration in English and Simplified Chinese. Server authorization and existing policy pins MUST remain authoritative.

#### Scenario: Keep package access available without a proxy
- **WHEN** sandbox administration is enabled but the proxy setting is absent or blank
- **THEN** the administrator can still create a package-only profile, sees a disabled approved HTTPS option and an explanation, and cannot create the latter by direct submission. No failed attempt adds a revision.

#### Scenario: Enable a distinct approved profile
- **WHEN** an operator configures the proxy and an administrator enables approved HTTPS
- **THEN** the option is available and a new profile records the selected policy. Existing package-only revisions, Agents and threads retain their access. The option does not change Worker DNS.

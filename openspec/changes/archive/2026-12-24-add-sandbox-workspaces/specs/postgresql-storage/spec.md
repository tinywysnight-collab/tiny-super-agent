# Spec Delta

## ADDED Requirements

### Requirement: Persist tenant-scoped project ownership and execution fences

Durable state SHALL enforce a single active assignment per thread participant, one active instance generation and one foreground owner per project. It MUST scope every assignment, operation, lease, revision and receipt to its owner. Existing threads and versions SHALL migrate without new privileges or allocations.

#### Scenario: Upgrade with occupied virtual paths
- **WHEN** the schema is upgraded twice with legacy versions, active threads and colliding virtual roots
- **THEN** existing authorization, files, checkpoints and receipts survive, no project access is granted implicitly and the resolved project prefix remains stable across restarts.

#### Scenario: Race creation and receipt publication
- **WHEN** two Workers compete to create an instance or acquire a project, and an expired holder later submits a result
- **THEN** a single current generation and owner win. The stale write is rejected. A committed operation retains one logical receipt, attribution and outcome after replacement. A foreign tenant or thread cannot bind or retrieve it.

#### Scenario: Preserve queue progress during slow provider calls
- **WHEN** a provider request stalls while another Worker claims work for a separate project
- **THEN** unrelated work proceeds without waiting on the provider call or a transaction held by its caller. Concurrent operations follow the documented lock order and recover without duplicate effects.

### Requirement: Preserve sandbox dispatch requirements across Worker changes

At first admission for a resolved participant the store SHALL persist the same-task project target only when deployment, profile, pinned grant and assignment enable sandbox work. A Skill alone MUST NOT set this target. New turns admitted while disabled have no target. A retry or resumption MUST retain the original requirement. Only a compatible sandbox Worker may claim targeted work. Normal ordering, leases and access checks still apply.

#### Scenario: Skip held work without consuming an attempt
- **WHEN** a disabled generation-2 Worker encounters a targeted queued Run before an independently eligible ordinary Run
- **THEN** it skips the first before claiming, changing attempts or reserving a lease, and processes the second. No provider request is made. A later capable Worker cannot redirect the held Run to another project.

### Requirement: Bind each sandbox call slot to one request

A sandbox operation SHALL have a unique logical slot independent of arguments and Worker attempts. Its stored request digest MUST distinguish a matching replay from conflicting arguments. An unresolved effect MUST retain the failed Run identity even after project recovery.

#### Scenario: Reuse a call ID across attempts and nested calls
- **WHEN** a replacement Worker sees the same logical call with identical input, and later sees changed input at the same slot
- **THEN** it reuses a completed outcome once or preserves the block on uncertainty, and rejects changed input without dispatch. Separate model turns or distinct helper invocations reusing the call ID remain independent.

### Requirement: Account for project and temporary volumes

The platform SHALL durably track ownership, generation, immutable identity, purpose and cleanup state of each managed volume and its temporary users. Cleanup MUST preserve unrelated and unverified volumes.

#### Scenario: Reconcile temporary claims after a failed setup
- **WHEN** preparation crashes after provisioning a Skill or review volume and cleanup encounters a claim with the same name but a different UID
- **THEN** the replacement is left untouched, the mismatch is reported and the operation stays pending. Verified orphan claims are reclaimed after detachment. Recycling preserves the primary claim. Confirmed project deletion leaves no owned volume behind.

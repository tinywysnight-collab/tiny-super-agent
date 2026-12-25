# Spec Delta

## ADDED Requirements

### Requirement: Dispatch Gemini image requests through structured SDK payloads

The Worker SHALL invoke Gemini image generation and editing using structured request and response models over the workspace's pinned HTTP transport, preserving ordered reference images, targeted `imageSize` downgrade retry on explicit field rejections, safety-block billing receipts, and per-run slot accounting.

#### Scenario: Generate and retry an image request without hand-assembled wire JSON

- **WHEN** an image-enabled Agent calls `generate_image` with reference images, `aspect_ratio`, and `size="2K"` against an endpoint that rejects `imageSize` on the first attempt and returns an inline PNG with usage metadata on the second attempt
- **THEN** the Worker dispatches the typed request over the pinned transport, strips only `imageSize` for the single retry, records exact usage and `run_model_requests` (`2` physical requests, `1` logical slot), and commits the validated image to the thread virtual filesystem.

# Verification — configure-reasoning-and-api-compatibility

## 2026-12-12 — pass

Verified against the integrated working tree. The schema is spec-driven. All 10 tracked tasks and four planning artifacts are complete. Three added requirements cover six scenarios. No blockers or outstanding warnings in this scope.

| Scope | Evidence |
| --- | --- |
| Agent configuration | REA-01 covered API persistence, defaults, omitted fields, immutable version changes and reloading Max in Chrome. See src/agentos/api.py lines 62–65 and 234–238, store.py lines 460–463 and 514–553 and tests/test_reasoning_policy.py. |
| Task conversations | REA-02 covered default, disabled and per-turn overrides in a temporary SQLite workspace. REA-03 covered HTTP 400 and 422 rejection with one retry omitting effort. REA-04 covered the explicit unsupported Claude outcome without a provider request. See src/agentos/deep_model.py lines 122–158, 255–259, 301–327 and 353–389. |
| Localization | REA-05 passed in Chrome. Changing the locale twice retained Low and an unsent draft. A new task transmitted High. See src/agentos/static/workspace.js lines 798–844 and 2312–2325 and tests/acceptance_ui.py test_reasoning_settings_and_bilingual_composer. |

## Recheck

The first browser pass exposed stale static resource versions and ambiguous selectors in the pre-existing fallback model test. Regenerated the content hashes, qualified the existing controls by name, and added the bilingual composer test. Extended the provider rejection test to both specified status codes. No change to routing or model execution logic was needed.

The final integrated checks passed with 419 backend tests, 91% coverage, 73 browser tests, locked dependency sync, Ruff, strict mypy, build and strict OpenSpec validation. REA-01 through REA-05 were covered by isolated automated equivalents. The UI check used Chrome with a disposable database. Model traffic used controlled HTTP fixtures. No paid endpoint, production workspace or manual live-provider replay was used. Claude transport is intentionally unsupported.

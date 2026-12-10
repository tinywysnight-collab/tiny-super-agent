# Implementation tasks

See the [manual end-to-end cases](testcases.md). Start each behavior change with a failing regression.

- [x] 1.1 Add workspace connection storage, Fernet encryption before SQLite writes and external master key provisioning, admin APIs, default selection and compatibility for existing Agent definitions, pending runs and receipts. Cover TC-01, TC-05 and TC-06.
- [x] 1.2 Add bilingual connection management and an explicit connection or workspace-default selector to Agent creation and editing. Cover TC-01 and TC-04.
- [x] 2.1 Resolve and persist bindings for new messages, clarification answers, routing decisions and delegated turns. Exercise duplicate submissions, internal continuations and Worker replacement while retaining versioned capabilities and approval identity. Cover TC-02 through TC-04.
- [x] 2.2 Use the recorded endpoint, model and credential reference in Router and Worker client construction. Attribute requests, receipts, tokens and cost coverage per turn. Cover TC-02 through TC-06.
- [x] 3.1 Run migrations, deterministic regressions, browser exercises and live model acceptance. Update the architecture and operations guide for turn binding. Record results for TC-01 through TC-06 and publish the casebook after verification.

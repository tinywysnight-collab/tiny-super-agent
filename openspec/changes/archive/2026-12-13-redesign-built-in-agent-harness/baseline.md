# Frozen baseline and implementation controls · 2026-12-12

The prior feature branch was published at `d50eebc10818650db3bcaf708286a412ff2e5a42` before Apply began. The control is a Git archive of that commit, not a live checkout. The isolated model is Qwen4-35B-A3B-oQ4e-mtp, using the local OpenAI-compatible endpoint, the server default effort, a 128,000-token context, one Worker, no Skill and one synthetic read-only MCP source per Reader. The engine uses Deep Agents 0.7.46. Each trial starts with a new temporary database. No deployment cost, time or usage budget was supplied. These trials can identify regressions but cannot qualify a production switch.

| Input | SHA-256 |
| --- | --- |
| Baseline Python modules in filename order, as hashed by matched.py | `75c9dca93d5880f0416525dfdbc93186b5473e61dc5788fffddfc956c7fe8450` |
| Frozen trial candidate, same algorithm | `1196fd30660c0984932bf748ef13976f04d610647afee0946b77d265ab62cfec` |
| Reapplied candidate for the [isolated smoke](implementation.md#isolated-qwen-observations), same algorithm | `d4898dc23753192d4064aa4abfcf9ecda07af73c6f665de533d8f604f2d2f22a` |
| uv.lock | `a06758748719e2caa12fc2ff867b88cad3e1dd111736a76101a050319a13ebdd` |
| tests/harness_acceptance/fixture.py | `aa6944d7d59ef471bf7bb2ff575e72abf1604332435b3f1ed29b55d74a831a7c` |

## Initial characterization

The prompt and key are recorded under [BH-09](testcases.md#bh-09--compare-equivalent-work). In both original sources Cedar line 16 changes retries from 2 to 8, Alder line 202 changes days from 30 to 7, and Birch line 389 changes opening from 09:25 to 08:10. A setting alone does not establish what happened in a running system.

| Initial baseline, direct | Supported | Omissions | Requests with receipts | Input | Output | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Three changed hunks | 3/3 | 0 | 6 | 25,103 | 1,378 | 19.44 |
| 400-line handbook | 3/3 | 0 | 8 | 63,108 | 2,051 | 31.68 |

Independent inspection found exact coordinates for all six findings. The first answer also extrapolated a possible deletion date from a setting and disclosed missing runtime context. The second used two windows covering all 400 lines. The first run repeated the MCP call, and each run had a failed local read or search. This initial capture predates the expanded metrics and is excluded from the alternating pairs.

## Control evidence

- BH-01 and BH-02 use `tests/test_answer_verification.py` and `tests/test_native_child_capabilities.py`. The ordinary numeral reaches the thread unchanged with one physical call. No plan, Skill, judge or child is required. A selected Skill is available to an eligible local child under its pinned version. The configured Agent test uses separate models and grants.
- BH-05 and BH-10 use `tests/test_native_parallel_children.py`. With identical independent assignments the old graph started and finished left before starting right. Its peak was one. The factory and candidate admitted both before either was released, reached two, completed right first and returned receipts in left/right order. Write-capable, unknown and interrupted batches remain serial. The child count in a queue measures different work from overlap within one graph.
- A separate collision probe reused a provider call ID in two sibling turns. Both saved results pointed at receipt 3 before the fix. The new assertion requires the two distinct original receipts and readable isolated paths.
- The [responsibility table](design.md#architecture) records the native features, integration gaps and targeted checks. Parent and child in the candidate use the same custom history projection and invoke a Deep Agents summarization subclass on selected messages. The checkpoint retains the transcript. Platform code binds the effective window after fallback, orders externally visible receipts, enforces grants, records actual usage and bounds retries. The verifier uses a separate read-only rubric with no business tools and ignores requests to regenerate the original answer. See the [Apply record](implementation.md) for the limits of this comparison.

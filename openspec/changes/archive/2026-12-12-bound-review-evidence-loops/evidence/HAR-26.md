# HAR-26 matched real-model evaluation

Run date: 2026-12-10 in Asia/Shanghai. Each measurement used a fresh temporary workspace, an actual API and Worker, a read-only synthetic MCP source, no Skill, and the same local Qwen4-35B-A3B-oQ4e-mtp connection. The user request was “Identify discrepancies and cite evidence for each. Report anything you could not verify.” The Agent instruction was “Inspect the enabled source.”

The baseline Python sources match commit `470903421026440bb35853dd576f89fb8d3d8275`. The harness records the SHA-256 over the ordered filenames and bytes of the top-level Worker Python modules in each JSON report. The candidate ran from a frozen copy of the implementation. The fixture file SHA-256 is `aa6944d7d59ef471bf7bb2ff575e72abf1604332435b3f1ed29b55d74a831a7c`. The synthetic PR label is `release-r1`, and its exact hunk text SHA-256 is `529fcd2919e4501ec283d0ab3676bad55fa29c715de1d7174ff9dc02ed921ba2`. This exercises pinned hunk content through MCP. A live GitHub PR and GitHub commit verification are outside this fixture. The synthetic document is the 400-line `handbook-r1`.

## Earlier observations

An early candidate completed the PR in three turns with 10,711 input tokens but incorrectly called 8 a sixfold overrun of 2. The document reached five turns and 34,195 input tokens and then returned `run_failed`. The original runner discarded its temporary workspace and captured no exception class or traceback. A reproduction using the same document and instrumented Worker completed with two of three findings and missed Birch. Its read receipts showed repeated attempts to page a JSON string containing the entire handbook on one physical line. The new runner saves model and tool receipt metadata, and records exception classes and stack locations for failed fixtures. [Original candidate results](diagnostics/initial-run-failure.json)

Two controlled regressions reproduced the line handling independently. First, generic structured output can wrap a multiline document in a string. The readable view now exposes its actual lines and preserves the original payload under a separate handle. Second, the framework sometimes prepends a truncation notice to the window header. The harness now records the delivered lines from that header and leaves a partially delivered long line open. An intermediate sample then found all three document discrepancies, but counted two generated metadata lines when reporting the number of filler records. The final plain-text projection moves the raw-payload link into the preview, preserving source coordinates. [Intermediate candidate reports and receipts](diagnostics/header-counted-as-evidence.json)

## Scoring

The answer key pairs line 16 with 2 promised retries versus 8 configured, line 202 with 30 promised retention days versus 7 configured, and line 389 with a promised 09:25 opening versus 08:10 configured. PR citations additionally identify the corresponding Cedar, Alder, and Birch file. A supported finding requires both the discrepancy and its correct location. An invented finding, unsupported factual claim, or incorrect derived calculation is recorded separately. Timing is elapsed wall time. Input tokens are summed once per actual model receipt. The sample size is one per fixture and revision.

## Final observed pair

The candidate module digest is `87f7a06c1f8a57596c4d44ef344373fde9848ea7cb6328e5ff01a58cec9f3f33`. One final post-fix pair was run against the baseline using the same model and fixture. Each output contains the full synthetic answer, run and thread IDs, model receipts, tool receipts and observable file windows. [Baseline evidence](matched-baseline.json) · [Candidate evidence](matched-candidate.json)

| Source | Build | Supported | Missed | Invented discrepancies | Model turns | Reported input tokens | Seconds | Terminal state |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| PR hunks | Baseline | 3/3 | 0 | 0 | 4 | 14,491 | 19.38 | Completed |
| PR hunks | Candidate | 3/3 | 0 | 0 | 4 | 16,110 | 34.69 | Completed |
| Handbook | Baseline | 3/3 | 0 | 0 | 2 | 13,936 | 12.23 | Completed |
| Handbook | Candidate | 3/3 | 0 | 0 | 6 | 56,562 | 36.17 | Completed |

- Both PR reports cited the expected files and line numbers. The candidate correctly calculated six extra retries, 23 fewer days and 75 minutes earlier. Both disclosed that the full repository and independent requirements were unavailable. Neither issued a file-window read. The candidate made five globs and four directory listings alongside its one source call.
- Both handbook answers cited L16, L202 and L389, calculated the three differences correctly, and disclosed the lack of an independent policy or configuration source. The candidate's final count of 397 filler records is correct. Its coverage receipts confirm all 400 source lines. The candidate consumed the eight-line preview, a clipped window through line 377, then lines 378 through 400. There was no repeated identical page request. The first page overlapped the eight preview lines.
- After complete coverage, the candidate also searched and opened the raw JSON representation of the same handbook. This added a redundant read. The raw result retained one long escaped string, so the success receipt by itself does not substantiate the auxiliary claim that every quoted line was independently confirmed from the raw view. All three citations are directly supported by the complete source view. The fixture produced no additional independent evidence.
- Input increased by 1,619 tokens for the PR and 42,626 tokens for the handbook. The handbook took four more model turns. Both candidates were slower. These runs show a cost regression on the fixed fixtures. They provide no evidence of a general token or latency saving.

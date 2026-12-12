# Super Agent 项目讨论记录

按讨论顺序记录问题、决定、实测结果和待办。时间使用上海时间。既有规格与验收保存在 [OpenSpec](openspec/) 和 [手动验收用例](testcases/)。

## 2026-12-10 · PR 跟踪、审查与会话历史

### 已发生

| 问题 | 结论与依据 |
| --- | --- |
| 在 Router 里跟踪 PR 时要指定助手吗？ | 可以直接给 PR 链接，让 Router 选择助手。原会话再次提到已跟踪的 PR 时，可以回到同一条任务线程。 |
| GitHub 普通评论会去哪里？ | 验收评论同步进原会话，保留 GitHub 作者。成员可以请求助手审查，再决定审查结果留在会话还是也发布到 PR。 |
| 怎么看清谁说了什么？ | 成员和助手分别署名。自动同步的 PR 更新显示为紧凑事件行，GitHub 评论带作者和原文链接。委派卡分开显示成员回答和子助手结果。 |
| 长回复如何显示？ | 最初约定默认折叠到三行，随后改为当前会话和委派任务区各自默认展开最新记录，较早的长回复可以单独展开。 |
| 审查按钮能更好认吗？ | 将 “Send to Agent” 改成“请求助手审查”。两个批准按钮有图标和目的地文字，“忽略”用带提示的叉号。普通刷新遇到旧脚本时曾出现审批字段读取错误，已复现、修复并用真实会话刷新验证。上述改动已推送到[界面修复提交](https://github.com/tinywysnight-collab/tiny-super-agent/commit/1a76cc39965e8e8ed412d618a032c3e90ebeaa3f)。 |
| 为什么助手说没有代码变动？ | 08:59 的回答对应旧提交。09:00 新提交同步；09:01 用户回复后，助手读取了银行代码审查技能和 11 个文件的 patch。当前一分钟轮询会记录新提交，自动对每个新提交发起复审仍是待讨论功能。之后又推送了[按钮间距从 8 到 10 像素的单行改动](https://github.com/tinywysnight-collab/tiny-super-agent/commit/0ed35805c928962782f1ee66c13c8d4cc6265694)，供后续同步测试。 |
| 为什么用量写“部分上报”，审查又为什么失败？ | 截图时该会话累计 10 次模型请求、9 份回执，共 140,344 tokens，估算费用约 0.124591 美元。最后一次模型请求从 09:03:17 等到 09:05:48，Worker 记录读取超时，页面只显示了通用错误。这次没有产出最终审查。 |

### 本次约定与待实现事项

- **运行中**：在原会话、输入框上方显示助手头像、三个动态小点和当前步骤。区分排队、读取工具和等待模型，显示等待时长。需要用户回答时停下小点，直接显示问题。
- **回看历史**：用户和助手的发言、追问与回答都要留在原会话。刷新或隔天回来，应能按时间看清哪一步做完、哪一步失败，以及后来有没有重试。动态小点只表示此刻正在运行；时间线保留实际发生的事件。
- **超时与重试方案**：失败位置显示可理解的原因，例如“代码已读取，等待模型回复超时”。讨论的首版方案是手动“重试审查”，针对同一提交并尽可能复用已读 diff。审查新提交是另一个选择。如果超时发生在对外发布阶段，重试前先核对远端是否已经发布。
- **后续验收**：用一次读完 diff 后的模型超时验证。重新打开会话，应能查到提交版本、已完成的读取、失败时间和原因；如果用户重试，两次尝试及各自结果都能回看。运行状态提示与重试入口本次仅完成讨论和记录。

相关材料：[MCP 变更规格](openspec/changes/archive/2026-12-10-add-http-mcp-connections/specs/http-mcp-connections/spec.md) · [MCP 手动验收](openspec/changes/archive/2026-12-10-add-http-mcp-connections/testcases.md)。

### 09:11 · 再次审查超时，是否因为消息太长？

用户本轮输入为 9 个字符。前两次模型请求都成功，分别上报 14,958 和 18,056 个输入 token。接着助手同时取了带逐文件 patch 的文件列表和整份 PR diff，两项工具结果合计约 12.5 万字符，内容有重叠。09:08:58 发起下一次模型请求，09:11:29 失败，Worker 确认是读取超时。该请求没有用量回执，现有记录不能确认实际发送的 token 数或服务端耗时原因。建议后续复审以已审提交为基线，只取新增差异，同时记录请求大小、耗时和错误类型，以便比较。

### 09:17 开始的最新改动审查

本轮已读取新提交和含按钮间距改动的 PR 文件列表。取回的仍是整个 PR 的文件列表，工具回执约 6.4 万字符。最后的模型请求等了 150 秒，Worker 再次记录读取超时，原会话没有收到本轮审查结论。三次连续超时的具体服务端原因仍未确定。

会话输入框上方的动态进度提示已在本地网页实现。手机宽度的真实会话在本轮运行中显示了助手名称、三点和 2:15 的模型等待计时。浏览器回归覆盖排队、工具、模型等待、刷新、切换语言，以及等待用户输入时停止显示。手动重试仍是讨论方案。

### 09:27 · 本机 Qwen 增量审查实测

独立本机测试工作区通过 oMLX 服务端鉴权，使用 Qwen4-35B-A3B-oQ4e-mtp 审查最新提交相对其父提交的实际 diff。Worker 完成一次模型调用，用时 20.1 秒，收到 3,542 个输入 token 和 158 个输出 token 的回执。助手准确识别按钮间距从 8 像素改为 10 像素，未发现阻塞问题。本次直接提供单行差异，没有测整条 GitHub 跟踪链路，和前三次 GLM 运行的输入也不同。

### 临时切换主工作区模型及回滚

主工作区 API 和 Worker 现使用本机 oMLX 的 Qwen4-35B-A3B-oQ4e-mtp。五条继承默认模型的既有任务一起切换，历史回执仍按原模型记录。原 PR 会话首次测试收到 Qwen 回执后因技能名带版本号失败；用登记名称继续后，两次技能读取成功，三份 Qwen 回执落库，单行 CSS 改动的审查结论已回到原会话。本轮直接附了增量 diff，未要求重新拉取整个 PR。

本机回滚说明保存于项目的 `.agentos/model-switch/ROLLBACK.md`。主工作区空闲时可运行 `.venv/bin/python .agentos/model-switch/switch.py glm`。已通过只读回滚预检，当前仍运行 Qwen。

### 切换模型后的 OpenSpec 核验

主工作区继续运行 Qwen。MCP 变更的 260 个后端、57 个浏览器用例及本地更换 Worker 的授权流程通过。还缺真实私有 PR 的 OAuth 和独立执行 PAT 验收；轮询游标也有一处设计差异。详见[核验报告](openspec/changes/archive/2026-12-10-add-http-mcp-connections/verification.md)。

### 私有 PR 验收与评论游标修复

普通评论和行内评论现在各自保存同步进度，失败批次不会提前写入任何一方的游标。261 个后端测试、57 个浏览器测试和本地授权换 Worker 验收通过。仓库转为私有后，匿名读取与原 owner 的 OAuth 读取均返回 404。首次授权使用独立工作区成员；Google 在自动化窗口拦截了登录，因此已改用普通 Chrome。独立执行 PAT 的只读验收仍需授权凭据。

首次授权已返回原测试会话。GitHub 成功识别仓库所属账号，但该授权看不到仓库所属账号下的应用安装，私有仓库和 PR 均返回 404。下一步是在 GitHub 为 Tiny Super Agent 安装或配置这个仓库，再验收读取。

GitHub App 安装后，首次授权成员在原测试会话重试成功。两份 OAuth 工具回执和最终回复均包含实际私有 PR 标题与最新提交，已对照远端确认。任务 6.1 仅余独立 Execution PAT 的私有读取。

独立 Execution PAT 验收完成。GitHub REST 确认目标 PR 为私有，助手通过仅绑定 bearer 读取工具的会话取得回执 56。标题与完整 head 在 GitHub、工具回执和最终回复中一致。MCP 变更 14 项任务全部完成，已发布验收手册，可归档。

### MCP 和 Skills 归档与上线验证

已批准的 PR 审查由原审批人授权执行。其他成员回答追问时，消息保留其署名；后续 GitHub 调用仍使用审批人的执行凭据。原审批人断开连接时，任务等待本人重新授权。双成员回归通过后，[MCP 变更](openspec/changes/archive/2026-12-10-add-http-mcp-connections/verification.md)已归档。

Skills 的上传错误改为显示在表单内。浏览器实测错误可见时能用鼠标打开账号菜单并切换语言。[Skills 变更](openspec/changes/archive/2026-12-10-publish-agent-skills/verification.md)已归档，主规格与两份手动验收手册均已同步。本地工作区继续使用 Qwen，已确认网页提供新版资源。

### 15:48 · PR #2 审查耗时长与 `worker.log` 失败根因排查

用户要求监测本机运行日志 `worker.log`，排查审查 `tiny-super-agent#2` 耗时过长并最终失败的原因。实时跟踪了 `Run 831cc37ddc594630953f358468efd493`（`15:36:55` 启动，`15:48:08` 报 `ReadTimeout` 失败，总耗时 11 分 13 秒）并比对了前序备份库中的 4 次失败运行（`cca697aa`、`c3dca6e7`、`d980eef5`、`6df1f1f3`），确认根因由四处叠加导致：

1. **非流式请求撞上 150 秒硬读取超时**：`src/agentos/deep_model.py` 固定发送 `"stream": False`，而 `src/agentos/main.py` 全局 `httpx.Timeout(150, connect=12)` 限制单次 HTTP 读取不超过 150 秒。当上下文累积至 7.5 万～15 万 input tokens 且模型需要生成数千至上万思维链与审查正文 token 时（例如 `831cc37d` 第 4 轮生成 14,176 output tokens 耗时 139.4 秒，第 11 轮在 149,879+ input tokens 下超过 150 秒），非流式连接在服务端算完前不会返回响应体，直接触发 `ReadTimeout`（Kimi 连续高 token 请求时还曾触发一次 `model_http_429`）。
2. **大工具结果存为单行 JSON 无法按行分页**：首轮未带目录过滤的 `pull_request_read(get_files)` 返回 318 KB 单行 JSON（`lines: 1`），转存虚拟文件 `/large_tool_results/...` 后 `read_file` 按行 `limit=30` 与 `grep` 无法有效切分，导致模型转而逐个调用 `get_file_contents` 拉取 `src/agentos/` 下 17 个完整源文件（含 72 KB 的 `store.py` 与 `workspace.js`），将输入迅速推高到 15 万 tokens。
3. **MCP 工具每次重建会话且全串行执行**：`src/agentos/deep_graph.py` 设 `max_concurrency=1`，`src/agentos/mcp_connections.py` 每次工具调用都重新执行 HTTP 握手与 `client.initialize()`，单次耗时约 8 秒；25 次工具调用仅串行网络往返即耗时约 3 分钟。
4. **退出清理未捕获 503**：`worker.log` 顶部的 `ExceptionGroup` 来自服务重启时 API 返回 `503`，而 `src/agentos/worker_plugins.py` 的 `finally: await self.post("drain")` 未捕获 `HTTPStatusError`。

待决策改进方向：将 `MeteredChatModel` 改为 `stream=True` 流式聚合并区分首包/流间隔超时；在同一 `run` 内复用 MCP `ClientSession`；对转存虚拟文件的 JSON 大结果做格式化换行以便按行分页；收敛代码审查 Skill 的整文件补读策略。

### 16:15 · 审查 `scope-pr-review-by-directory` 变更进展与代码问题

在 Codex 工作树（`fix/check-delegation`）执行了 `openspec validate --all --strict`（12/12 通过）、`ruff`、`mypy --strict`（25 个文件通过）及 `test_directory_scoped_pr_read` 单测（通过），审查结论如下：

1. **任务完成度**：`tasks.md` 共 6 项任务，目前仅实现了 Task 1–2（`mcp_connections.py` 的 `review_directories` 目录过滤与分页）；真正解决超时与长耗时的 **Task 3（物理行渲染与上下文预算）、Task 4（SSE 流式模型调用）、Task 5（同 Run 复用 MCP 会话）、Task 6（单文件失败容错与续审）均尚未开始编码（仍为 `[ ]`）**。
2. **Task 1–2 已写代码的 5 项缺陷**：
   - `review_directories` 未剥离前导 `/` 与首尾空白（传 `"/src"` 会通过校验但静默匹配 0 个文件），也未拒绝 `..` 路径段；
   - `page` 或 `perPage` 为 `null` / 字符串时在 `scoped_pr_page` 抛出未捕获的 `TypeError`，会导致整轮运行失败；
   - `scoped_pr_page` 假设所有 MCP 内容块均含 `"text"` 且 `json.loads` 必为数组，遇到混合 `resource` 块或字典包裹结构会报错；
   - 重命名移出目标目录的文件未检查 `previous_filename`，会被漏审；
   - `testcases/scope-pr-review-by-directory.md` 在未完成 `verify` 前提前生成且仅含 `TC-01..02`，与变更目录下的 `testcases.md`（`TC-01..06`）不一致。

### 2026-12-10 · Local verification handoff

The team agreed to share one local marker per verified change across linked worktrees. The main checkout holds the markers and Git ignores them. The current PR review change has completed Apply and is awaiting formal Verify.

### 2026-12-10 · Verification and worktree consolidation

The integrated verification passed delegation checks. It found a metadata loss in paged GitHub file results and three outstanding review issues involving the context budget, continuation and publication reconciliation. The PostgreSQL migration is still a draft. Each active change has its own verification report.

At the user's request, the primary checkout on `feature/mcp-and-skills` was fast-forwarded to include the paging and delegation commits. The remaining implementation files, reports and migration draft were copied into this checkout and compared with their source worktrees. The user will run Verify and Archive for each change here.

The user subsequently requested Verify in the primary checkout. The 300 backend tests, 60 browser tests and isolated Qwen delegation acceptance passed. Additional probes reproduced four issues across paging and PR review. Only `validate-delegation-inputs` received a refreshed local handoff marker. The migration is still a draft and all four changes remain active.

The user then requested removal of empty changes. The unstarted `migrate-to-portable-postgres` draft was removed from the primary checkout and its linked worktree. Three active changes remain.

The verified delegation change was archived and its two scenarios were synchronized to the main specification. The paging and PR review changes then passed re-verification after fixes for structured evidence, evidence budgeting, PR revision binding and comment reconciliation. The full regression passed 305 backend tests and 60 browser cases. Isolated live Qwen checks passed for both changes. Both casebooks were published and both changes remain active and ready for archive.

### 2026-12-10 · Review harness proposal

A MiniMax review with a Skill exhausted a provider limit after 179 model requests. A GLM review without the Skill completed in 83 requests and still reread overlapping ranges. The user requested a change to remember read ranges and start synthesis after repeated turns produce no new evidence. The [proposal](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/proposal.md) uses three consecutive turns as an initial threshold. Planning is complete. The user will run additional baseline tests before implementation and signal when the prior task can be cleared.

## 2026-12-10 — GitHub tool discovery and review progress

The administrator refreshed the GitHub MCP connection after granting permissions. The existing catalog remained at 46 tools, including the check-run operation in the PR reader. Connections now shows per-server progress and counts even when a refresh returns the same tools. Registration, server actions and GitHub Sync settings have distinct placements. The browser regression covers registration, refresh, failure and retry. See [connection management](openspec/changes/archive/2026-12-10-redesign-mcp-connections/apply-evidence.md).

The review Worker now summarizes after three consecutive evidence turns that add nothing, restores progress within the same revision and authorization, and reports denied supplemental CI evidence while completing the code review. The adapter owns CI semantics. See [review acceptance](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/apply-evidence.md). Local development moved from the current tip of feature/mcp-and-skills to feature/review-harness-and-connections to preserve the remote test PR.

The follow-up Connections case CON-04 reproduced an open registration losing its fields during a page redraw. The form now retains its draft in the current page during locale and discovery updates. Cancel and navigation clear it. Chrome verified both behaviors.

## 2026-12-10 — Verify and archive Connections

Discovery now spins the refresh icon inside its button and shows the counts below after completion. Verification found untranslated OAuth fields in the Chinese form. The corrected form passed the desktop, phone and member regressions. The casebook and main HTTP MCP specification were synchronized before archiving. See the [verification report](openspec/changes/archive/2026-12-10-redesign-mcp-connections/verification.md) and [manual acceptance](testcases/redesign-mcp-connections.md).

## 2026-12-10 — General Worker review follow-up

The user requested four fixes in the active harness change before the next code review. An external write with a lost response keeps a durable pending record. The GitHub comment adapter bounds its confirmation reads. Shared delegation and forced completion follow the user's requested output format. The [apply evidence](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/apply-evidence.md) records an independent stock and delivery task, a JSON translation, and both uncertain-write cases. The wider harness change remains active.

## 2026-12-10 — Workspace controls and general Worker acceptance

The user asked to review these changes independently. The running workspace now renders the requested blue primary controls, Agent avatars and Conductor. HTTP(S) addresses in conversation text and connection endpoints are links. The user reserved text styling for the message disclosure and execution log shortcut. See the [UI casebook](testcases/refine-workspace-ui.md).

The [Worker acceptance evidence](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/apply-evidence.md) records the no-Skill and Skill-enabled comparisons, ordering of parallel read receipts, bounded model and tool attempts, and recovered writes. A live document run exposed a multi-line MCP response packed into a single displayed line. Its read-back behavior was added to the ordinary tool path. Performance measurements use the local Qwen service and synthetic sources.

## 2026-12-10 — Shared conversation colors and Agent model selection

The workspace shows the signed-in member's messages in pale green, teammates in pale blue and Agents in soft gray. Agent model changes use the fields supported by the serving API. The [manual casebook](testcases/refine-workspace-ui.md) includes shared-thread and model-switch acceptance steps.

## 2026-12-10 — Harness code review

The user requested a code review of the current harness implementation in [bound-review-evidence-loops](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/tasks.md) on `feature/review-harness-and-connections`. Automated checks passed (`ruff`, strict `mypy`, strict `openspec validate`, and 381 `pytest` cases). The review identified four P0 runtime/concurrency defects (`RETRY_SECONDS` capping full retried streaming generation in `deep_model.py`, unsynchronized/unsafe `RunSessions.close_server` teardown under concurrent MCP calls in `mcp_connections.py`, unreleased `pr_publication_attempts` markers on non-permission `reply.isError` in `mcp_connections.py`, and cancellation deadlock risk in `ToolBatch.slot` in `tool_batch.py`), plus P1 SSE EOF/index parsing, plugin `5xx` write-fence release, and the HAR-26 token/latency regression. Live inspection of the pilot runtime (`5184`) also confirmed the running API/Worker were started at `17:49` on pre-harness code and that serial tiny-window `read_file` loops were driving 3.5M–10.7M input tokens.

The user asked to fix these findings inside the active harness change and update the specs. Updated `specs/task-conversations/spec.md`, `tasks.md` (`R5`–`R8`), and `testcases.md` (`HAR-40`–`HAR-43`), implemented all fixes across `deep_model.py`, `model_stream.py`, `mcp_connections.py`, `tool_batch.py`, `pending_writes.py`, `deep_graph.py`, `evidence_harness.py`, and `.gitignore`, and verified with `ruff`, strict `mypy`, `uv build`, strict `openspec validate`, and `pytest` (386 passed).

The user then asked for a second review focused on making the general-purpose harness robust on multi-hundred-file workloads without any hardcoded GitHub logic anywhere in the harness, updating the OpenSpec artifacts, and applying the improvements. Audit findings and implemented changes (`R9`–`R12`, `HAR-44`–`HAR-47`): (1) removed the `"github_readme"` literal from `evidence_harness.py` so the harness modules contain zero GitHub/PR tokens; (2) occupied Deep Agents' `SummarizationMiddleware` slot with a deterministic pass-through (`TranscriptHistoryMiddleware`) so large runs never fire hidden 150k+ token `tools=[]` LLM summarization requests that burn budget and trigger HTTP 429; (3) unpacked multi-line string fields in large JSON objects/collections onto physical lines and generated a provider-neutral `/large_tool_results/index/<id>` line-offset directory (derived purely from short scalar fields) for 8+ records; (4) exempted local in-memory readers (`read_file`, `grep`, `ls`, `glob`, `read_child_evidence`) from the default 64-call external `TOOL_LIMIT`, enabled concurrent `read_child_evidence`/`read_skill` batches, added second-tier history condensation for high-turn parallel batches, and bounded unread-handle disclosures; and (5) fixed `delegate_contexts` decline recovery on standalone Agents without workspace specialist candidates. When checking readiness on `5184`, run `0348af1b` (`22:42`) also exposed two general-harness issues when `pull_request_read` (`get_files` and `get_diff`) ran inside an in-process `task` subagent: the pre-existing MCP catalog had not yet recorded `readOnlyHint` annotations in `mcp_readonly_tools`, and concurrent subagent calls inherited the parent `task` call's `dispatch_step`, colliding on `dispatch_key` (`tool_outcome_unknown`). Added `R13`/`HAR-48`: `mcp_connections.declared_readonly` + `mcp_annotation_sync` + `backfill_readonly_catalog` automatically preserve and backfill server-declared `readOnlyHint` annotations on first run session without manual refresh, while `tool_batch.substep` assigns each independent call in a batch (main graph and `task` subagent) its own deterministic step key reused only when retrying that exact step. Open work: restart `5184` API and Worker processes, then run Verify and Archive.

Live run `350054af` (`k3.1-pro`) completed 145 tool calls in 28 turns using 955k input tokens (down from 10.78M) with zero HTTP 429s or `tool_outcome_unknown`, and read 100% of the 4,987-line PR diff via `/large_tool_results/index/`, but stopped on `review_no_progress` after re-reading compacted lines and emitted a 141-character mid-investigation remark instead of a final conclusion. Root causes fixed in `R14`/`HAR-49`: (1) `EvidenceHarness.awrap_model_call` now appends an explicit closing `HumanMessage` (`Tool execution is closed...`) to the tool-free synthesis request instead of ending on a `ToolMessage`; and (2) `EvidenceHarness.observe()` now uses `len(content.splitlines())` so trailing newlines no longer create phantom unread offsets for completed files. Verified with `ruff`, strict `mypy`, strict `openspec validate`, and 56 harness/bounds tests.

## 2026-12-11 — Preserve findings during compaction and transcript recovery

The user asked whether aggressive history compaction could lose important findings and approved tightening compaction and recovery (`R15`/`HAR-50`). Updated `specs/task-conversations/spec.md`, `tasks.md`, and `testcases.md`, then implemented: (1) `model_history.compact_history` second-tier condensation now preserves `Unverified`/`Error` notices alongside assistant-authored findings and `/run_history/` pointers; (2) `deep_model.MeteredChatModel._complete_turn` expands the history budget fraction to at least `0.8` during the tool-free reserved synthesis turn so more uncompacted context is retained when writing the final deliverable; and (3) `evidence_harness.EvidenceHarness.batch` treats valid `/run_history/` transcript recovery as productive (`streak = 0`) even when paired with an already-covered saved-evidence reread. Verified with `ruff`, strict `mypy`, `uv build`, strict `openspec validate`, and 73 harness/compaction/bounds tests passing. Follow-up review fixes: required non-empty, first-time `/run_history/` slice keys (`matches`) before resetting the no-progress streak so empty past-EOF or repeated transcript reads cannot loop indefinitely, and rejected whitespace-only forced summaries as `empty_summary` (`review_summary_failed`) while keeping user-requested deliverable formats untouched (59 harness/bounds tests passing). Tightened `/run_history/` progress accounting further to track actual delivered line intervals (`self.coverage`) rather than requested `limit` values so changing `limit` (`50`/`60`/`70`/`80`) on an already-read transcript slice cannot reset `streak`, while keeping forced summary output unwrapped (`HAR-39`).

Live PR #2 validation (`banking-code-review` skill, 128k context): `GLM-5.4` completed in 15 turns / 57 tool calls / 718k input tokens (4m55s) with a 5,429-character structured review and zero errors. `Kimi-3.1` reached its provider usage quota (`model_quota_usage`) after 33 turns / 1.73M tokens because its in-process `task` subagent ran 31 turns outside `EvidenceHarness`. Fixed in `R16`/`HAR-51`: attached `EvidenceHarness.for_subagent()` to the framework `general-purpose` subagent in `deep_graph.py` with per-subagent turn ceiling, coverage/streak/cycle/dispatch guards, and `subagent_synthesis` without consuming the parent's `review_synthesis` reservation (localized in `strings.js`; `ruff`, strict `mypy`, strict `openspec validate`, and 69 subagent/harness tests passed). Next: run live PR #2 review on `MiniMax-M4`.

`MiniMax-M4` live PR #2 validation (`banking-code-review` skill, 128k context) completed cleanly in 7m30s: 25 turns / 74 tool calls (0 failures, 0 HTTP 429s, 4 `read_skill` calls) / 1,240,863 input tokens (down 8.7x from 10.78M / 167 turns pre-harness), delivering an 8,526-character structured review report. Follow-up subagent review fixes: isolated subagent `acting_scope` (`["subagent", step]`) so replacement parent Workers never inherit a subagent's `streak=3` stop state, and added `deep_model.reserved_summary()` `ContextVar` so subagent tool-free final summaries also run as single-attempt (`no retry/fallback`) with `>= 0.8` history budget while leaving the parent's `review_synthesis` untouched. Full OpenSpec Verify passed on 2026-12-11 (`51/51` tasks, `397` tests at `92%` coverage, `ruff`, strict `mypy`, `uv build`, strict `openspec validate`); refreshed [verification.md](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/verification.md), published [testcases/bound-review-evidence-loops.md](testcases/bound-review-evidence-loops.md) (`HAR-01`–`HAR-51`), and updated `code-success-flag/bound-review-evidence-loops.md`.

## 2026-12-11 — History-first harness re-verification

The requested re-verification closed the HAR-50 finding. A restored harness retained the first standalone transcript read and reserved synthesis on the third stale mixed read. The full backend suite, targeted Chrome cases and clean-workspace model smoke passed. The [verification report](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/verification.md) records the results. The casebook is published and the active change is ready for archive.

## 2026-12-11 — Independent HAR-51 re-verification

Replayed parent recovery and a child synthesis HTTP 429, verified the full backend suite and two browser scenarios, and synchronized the HAR-51 manual steps. The private PR comparison remains paused. See the [verification report](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/verification.md).

## 2026-12-11 — Four-model live PR #2 benchmark

Ran a sequential 4-model live benchmark on PR #2 (`101` files, `+2452 / -712`) against the verified `bound-review-evidence-loops` build (`5184` pilot workspace, `Code Assistant` with `banking-code-review` skill, `128k` context for cloud models and `32k` for local Qwen):

- **`Kimi-3.1` (`k3.1-pro`, `128k` ctx)** — `failed` (`model_quota_usage`) after `15m 41s`, `38` model turns, `142` tool calls, `1,862,707` input / `28,969` output tokens. Subagent harness and scope isolation (`["subagent", "turn-30/0"]`) ran live with zero harness/tool errors; failure was external provider account quota exhaustion.
- **`MiniMax-M4` (`MiniMax-M4`, `128k` ctx)** — `failed` (`run_deadline` during final synthesis) after `6m 40s` (`220s` evidence collection + `180s` finalization timeout), `22` model turns, `46` tool calls, `1,142,133` input / `17,968` output tokens. Entered `review_synthesis` (`review_no_progress`) cleanly with zero collection errors; slow final reasoning exceeded `FINALIZATION_SECONDS = 180.0`.
- **`GLM-5.4` (`glm-5.4`, `128k` ctx)** — `completed` in `7m 55s`, `25` model turns, `62` tool calls, `1,325,501` input / `26,954` output tokens, delivering a `4,893`-character structured review with zero errors (2/2 consecutive live completions on PR #2).
- **`Qwen4-35B-A3B-oQ4e-mtp` (local OMLX, `32k` ctx)** — `completed` in `3m 40s` (fastest), `23` model turns, `30` tool calls, `574,776` input / `13,259` output tokens (lowest token usage), delivering a `3,832`-character structured `banking-code-review` report with zero harness/provider errors.

Open work: decide whether to switch `Code Assistant` in the pilot workspace back from local Qwen to `GLM-5.4`, whether to raise `FINALIZATION_SECONDS` above `180s` for slow reasoning synthesis models, and when to archive `bound-review-evidence-loops`.

## 2026-12-11 — R17 / HAR-52 budget tightening, late/nested subagent guard, and 300s finalization

Inspecting the failed `Kimi-3.1` run (`5a9ffc7e`) showed that after 29 parent turns it proposed two `task` subagents at turn 30; the first subagent re-fetched PR data and ran 8 turns before the second hit `model_quota_usage` at `1.86M` input tokens. The user asked to apply the general harness fixes directly inside `bound-review-evidence-loops` (`R17`/`HAR-52`): tightened default `INPUT_LIMIT` (`3,000,000 -> 1,500,000`), `TURN_LIMIT` (`64 -> 36`), and `sub_turn_limit` (`<= 12`); extended `FINALIZATION_SECONDS` (`180.0 -> 300.0`) for slow-reasoning final synthesis; blocked nested `task` calls inside subagents (`subagent_blocked` / `nested_subagent`); blocked late parent `task` calls once >= 60% of input/turn/time budget is spent (`subagent_blocked` / `late_budget`); added wrap-up guidance to `budget_warning`; and localized `subagent_blocked` in `src/agentos/static/strings.js`. Verified with `ruff`, strict `mypy`, strict `openspec validate` (10/10), `uv build`, and `pytest` (**399 passed, 92% coverage**); refreshed [verification.md](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/verification.md), republished [testcases/bound-review-evidence-loops.md](testcases/bound-review-evidence-loops.md), and refreshed `code-success-flag/bound-review-evidence-loops.md`.

Live R17 re-test on PR #2:
- **`Kimi-3.1`** (`task 7ce95d95`): `19` turns / `88` tool calls / **`617,331` input tokens** (down 3x from `1.86M`, zero `model_quota_usage`). Triggered `subagent_synthesis` (`subagent_turn_limit=12`) at `721s`, then streamed continuously for `300s` until `FINALIZATION_SECONDS=300.0` killed it (`run_deadline`), aborting the parent run.
- **`MiniMax-M4`** (`task c9e71fea`): `25` turns / `40` tool calls / `1,245,718` input tokens (`235s` collection, 0 errors). Entered `review_synthesis` (`review_no_progress`), then streamed continuously for `300s` until `FINALIZATION_SECONDS=300.0` killed it (`run_deadline`).
- **Diagnosis**: Neither run hit `httpx.Timeout(150)`, proving both models were actively streaming tokens across all `300s` of forced synthesis — driven by expanding `budget_fraction` to `0.8` (~100k tokens, breaking KV-cache prefix reuse on the synthesis turn) and long reasoning generation on `tools=[]`.

## 2026-12-11 — R18 / HAR-53 max-reasoning synthesis stability, working notes, and subagent failure isolation

The user confirmed from provider documentation that `GLM-5.4` defaults to thinking off while `MiniMax-M4` and `Kimi-3.1` default to max reasoning (non-disableable), explaining why `GLM-5.4` finished synthesis in `81s` while `MiniMax-M4` and `Kimi-3.1` streamed past `300s` when `0.8` history expansion dumped ~100k tokens into forced synthesis. Implemented `R18`/`HAR-53` in `bound-review-evidence-loops`: kept `budget_fraction` consistent on reserved synthesis (`deep_model.py`) to preserve KV-cache prefix reuse, raised `FINALIZATION_SECONDS` to `600.0` (with 150s stream idle read timeout catching stalls), isolated subagent synthesis timeouts/failures as recoverable messages back to the parent, aligned `SUBAGENT_BUDGET_FRACTION` to `0.8`, added optional `/working_notes.md` note-taking guidance + direct injection on synthesis and subagent handoffs, and added concise delegation/synthesis instructions. Verified with `ruff`, strict `mypy`, strict `openspec validate` (10/10), `uv build`, and `pytest` (**400 passed, 92% coverage**); republished [testcases/bound-review-evidence-loops.md](testcases/bound-review-evidence-loops.md), updated [verification.md](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/verification.md), refreshed `code-success-flag/bound-review-evidence-loops.md`, and restarted `5184` (no live model run executed per user instruction). Future work noted: Agent-level reasoning toggle / default `reasoning_effort` / API compatibility type (`OpenAI` now, `Claude` later) plus per-turn chat adjustment.

## 2026-12-11 — Configure Agent reasoning, per-turn effort, and API compatibility

Created and applied OpenSpec change [configure-reasoning-and-api-compatibility](openspec/changes/archive/2026-12-12-configure-reasoning-and-api-compatibility/tasks.md):
- Added additive SQLite tables `version_reasoning_policy` and `run_reasoning_overrides` in `src/agentos/schema.sql`.
- Extended `Store` (`src/agentos/store.py`) and FastAPI routes (`src/agentos/api.py`) for Agent `api_compatibility` (`openai` | `claude`, default `openai`), `reasoning_enabled` (default `false`), default `reasoning_effort` (`low` | `medium` | `high`, default `medium`), and per-turn `reasoning_effort` overrides on `POST /api/tasks` and `POST /api/threads/{thread}/messages`.
- Updated `MeteredChatModel` (`src/agentos/deep_model.py`) to fail cleanly with `claude_api_not_supported` when `api_compatibility="claude"`, send `reasoning_effort` when enabled (preferring run override over Agent default) and trace it in `model_request`, and strip+retry on HTTP `400`/`422` provider rejection.
- Added bilingual Agent configuration controls (`models.js`, `strings.js`) and a per-turn chat composer `reasoning_effort` selector (`workspace.js`, `workspace.css`) shown whenever the active Agent has `reasoning_enabled=true` (preserving selection across language switches).
- Verified with `ruff`, strict `mypy`, strict `openspec validate` (11/11), `uv build`, and `pytest` (**406 passed, 92% coverage**, including 6 new tests in `tests/test_reasoning_policy.py`), and restarted `5184`. Open work: run OpenSpec `verify` on `configure-reasoning-and-api-compatibility` (including browser UI check) before archiving.

Live `reasoning_effort="medium"` validation on PR #2 (`R18` + `configure-reasoning-and-api-compatibility` on `5184`):
- **`Kimi-3.1` (`medium`)** (`task 003844c1`): accepted `reasoning_effort="medium"` with zero 400s; parent completed 4 turns in **57.9s** (~14s/turn vs 38s/turn previously) and split PR #2 into **3 delegated child tasks** (`delegate_contexts`, `awaiting_children`); Child 1 ran 14 turns before Kimi's rolling account quota (`model_quota_usage`) triggered at 488k combined input tokens.
- **`MiniMax-M4` (`medium`)** (`task 1c599ea8`): **`completed`** in **5m 43s (`343.2s`)**, 25 turns / 39 tool calls / `1,574,252` input / `24,346` output tokens, zero errors. After receiving `budget_warning` (`206k` remaining), it wrapped up naturally without even needing forced `review_synthesis`, delivering a **4,273-character** structured review report.

## 2026-12-12 — Add `max` reasoning effort and raise default `history_budget_fraction` to `0.8`

Updated `configure-reasoning-and-api-compatibility` (`4.3`) to support `max` in `reasoning_effort` (`low` | `medium` | `high` | `max`) across API, Worker, and bilingual UI (`strings.js`, `models.js`, `workspace.js`), and raised default `history_budget_fraction` from `0.5` to `0.8` (`model_history.py`, `store.py`, `api.py`, `models.js`). Verified with `ruff`, strict `mypy`, strict `openspec validate` (11/11), `uv build`, and `pytest` (**407 passed, 92% coverage**), updated pilot `Code Assistant` to `history_budget_fraction=0.8`, and restarted `5184`.

## 2026-12-12 — Upgrade Agent Harness v2 (`upgrade-agent-harness-v2`)

Created and implemented all 4 stages in [upgrade-agent-harness-v2](openspec/changes/archive/2026-12-12-upgrade-agent-harness-v2/tasks.md):
1. **Stage 1 (Virtual evidence files + Manifest + `query_saved_result`)**: Extended `deep_graph.evidence_files` and `evidence_preview` to materialize `<dir>/manifest/<name>.json` and per-item virtual files under `<dir>/items/<name>/` for large structured JSON payloads (keeping raw/index/monolithic handles intact) and added parallel-safe built-in read-only `query_saved_result(path, key, filter_expr, limit)` exempt from external `TOOL_LIMIT`.
2. **Stage 2 (Visible budget + Gentle wrap-up + Explicit Unverified section)**: Surfaced `[Budget: turn X/Y | input A/B]` on every collection turn, added gentle wrap-up guidance before hard stop while tools remain available, and required forced synthesis to place unverified claims in an explicit `Unverified / Low Confidence` section.
3. **Stage 3 (Structured working notes + Early two-tier compaction + Observable degradation)**: Guided structured `/working_notes.md` (`Checked`, `Confirmed Findings`, `Pending / Unverified`), added early Tier-1 `clear_old_tool_outputs` (~55% window, zero LLM cost) and Tier-2 bounded LLM semantic compaction (~72% window) that explicitly logs `compaction_degraded` (localized EN + zh-CN) before falling back to Tier 1 on error.
4. **Stage 4 (Subagent structured findings + parallel `child_limit=4`)**: Raised default isolated `child_limit` from `3` to `4` in `delegation.py` and updated `delegate_contexts` guidance for manifest-driven slicing and concise structured findings return.

Verified with `ruff`, strict `mypy`, strict `openspec validate` (12/12), `uv build`, and `pytest` (**413 passed, 91% coverage**, including 6 new tests in `tests/test_harness_v2.py`), and restarted `5184` (1 API + 5 parallel workers).

Live Harness v2 benchmark (`GLM-5.4`, `reasoning_effort="max"`, `banking-code-review` v2, `history_budget_fraction=0.8`, 5 parallel workers, `child_limit=4`) on PR #2 (`task 94b13875`):
- **Outcome**: **`completed`** with **0 errors / 0 HTTP 429s**, delivering a **5,626-character** structured review report with explicit `## 未验证 / 低置信度 / 未完成` section and `【直】/【子】/【未】` evidence tags.
- **Parallel split & timing**: Parent split PR #2 into 3 isolated child tasks in `158.7s` (7 turns, `154k` in); all 3 children executed truly in parallel (`CHILD-2`: `320.2s` / 15 turns / `841k` in; `CHILD-0`: `427.0s` / 17 turns / `844k` in, using `query_saved_result: 2` + `/working_notes.md`; `CHILD-1`: `531.1s` / 28 turns / `1,557k` in, final synthesis `~126s`); parent synthesis run `b51734da` finished in `820.7s` (33 turns, `1,609k` in, final `review_synthesis` turn only `~128s` at `56,415` context vs `494s` pre-v2).
- **Compaction & total**: Grand total `100` turns / `5,007,533` input (`363,584` cached) / `146,878` output; Tier-1 early clearing ran `42` times keeping every turn's context at `56k–70k` (`44%–55%`), `0` Tier-2 degradations.
- **Actionable finding**: In post-delegation synthesis (`reports is not None`), the parent still retained the framework `task` tool and spawned 2 extra `task` subagents (adding ~12 min and ~1.6M input tokens); stripping `task` in `IsolatedContexts` when `reports is not None` would cut total runtime in half.

## 2026-12-11 — Five Workers on 5184

Scaled the existing standalone Worker pool to five on the same database. New isolated-context batches default to three concurrent children. The explicit Agent limit and previously persisted batch limits remain in effect. Five-process queue acceptance and the real-model browser smoke passed. See [HAR-35](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/testcases.md#har-35--child-contexts-are-bounded-and-resumable).

## 2026-12-12 — Track the Worker receipt-ordering deadlock

Opened [fix-tool-receipt-ordering-deadlock](openspec/changes/archive/2026-12-12-fix-tool-receipt-ordering-deadlock/README.md) after the PR #2 benchmark. All 15 GLM requests had responses. Two history reads completed, but a third saved-result read in the same batch waited indefinitely for a predecessor in ToolBatch.slot. The change targets the shared Worker. Acceptance requires ordered, exactly-once receipts, continued execution after the batch, and release of waiting siblings on failure or cancellation. The change is at the New stage.

## 2026-12-12 — Verify mixed tool receipt ordering

Replayed the reported two history reads and saved-result read through the Worker. The old code timed out after recording only the two history receipts. The fix brings local returns and forwarded calls into the same parent batch and preserves predecessor order across cancellation. All three casebook scenarios, 415 regression tests and an isolated real-model browser smoke passed. The [verification report](openspec/changes/archive/2026-12-12-fix-tool-receipt-ordering-deadlock/verification.md) records the evidence. The change remains active for review.

## 2026-12-12 — Why a max-effort review of PR #2 takes 25 minutes and 5M tokens

The user asked where the code wastes time and tokens on large PR reviews. Analysis only; no code changed. Findings come from the stored receipts of `task 94b13875` and its three children:

- **Prefix cache loss**: cached input fell from 64% (GLM run `b40fe134`, before Harness v2) to 7%. `EvidenceHarness.awrap_model_call` appends the changing `[Budget: ...]` line to the system prompt, ahead of all history. On uncompacted turns, hits stayed at or below the first-turn prefix (about 14.5k tokens). An A/B run is still needed to confirm the size of the effect.
- **Second review after delegation**: the synthesis run kept `task`. Two serial subagents used 1.16M of its 1.61M input tokens and 488 of its 821 seconds. They made 19 of its 25 file requests. `read_child_evidence` was never called.
- **Budget scope**: `INPUT_LIMIT` applies per run, so each child and the synthesis receive a fresh 1.5M.
- **Split threshold**: the Skill delegates at 100 total files including documents. PR #2 has 101 files, of which 47 are under `src/` or `tests/`.

Open work: the user decides whether to apply the fixes in `upgrade-agent-harness-v2`.

## 2026-12-12 — Cache-stable requests and single-pass synthesis

The user asked whether a shared review budget could starve a large PR. It could at 1.5M: the PR #2 split needs about 3.84M without the repeated review. That budget stays deferred until a retest supplies real usage. The user approved the first three fixes, added as Stage 5 of [upgrade-agent-harness-v2](openspec/changes/archive/2026-12-12-upgrade-agent-harness-v2/tasks.md):

- Changing status moved from the system prompt to a trailing platform message, outside the `external_data` envelope. The system prompt now stays constant across collection turns.
- Tier 1 clearing runs in batches from 55% down to 40%. It replays request boundaries, so the rewritten history stays fixed between batches.
- The parent no longer has `task` after isolated reports return. Its guidance is to merge completed slices and spot-check consequential findings.

Verification: `ruff`, strict `mypy`, strict `openspec validate`, `uv build` and 418 tests passed (91% coverage). Scripted test models now receive requests without the trailing status through a fixture in `tests/conftest.py`; tests marked `raw_requests` check the exact payload. An offline replay of 13 stored transcripts compared the old and new clearing rules. The reusable share of history rose in every transcript, for example from 46% to 75% and from 36% to 57%. The replay assumes unchanged model behavior and does not measure provider cache hits.

Open work: the live PR #2 comparison (task 6.5) has not run, and the Workers on 5184 still run the earlier code. Code reading also showed that Tier 2 semantic compaction keeps only the last four messages, which can drop the user's request or split a parallel tool batch. It has not triggered in recorded runs and is not fixed here.

## 2026-12-12 — GLM max replay after the receipt ordering fix

The user requested a fresh PR #2 review with the latest Worker and Skill available at launch and live progress. Task `7196097a` ran from 08:35 to 08:48 local time with four isolated Workers on source digest `7fd33d1352be`, history fraction 0.8 and banking-code-review v2. The Agent read SKILL.md and used one Worker. All 16 model calls returned, with 765,754 total tokens and 52 tool calls. Six MCP reads were denied. The harness requested a final answer on lack of progress. GLM produced a conditional recommendation based on the available diff. All 42 read_file calls completed, though this run did not repeat the exact mixed transcript and saved-result sequence from [ORD-01](testcases/fix-tool-receipt-ordering-deadlock.md). This run predates the later prompt and cache changes. The local report and receipts are under `.agentos/benchmarks/pr2-reasoning/glm-max-after-receipt-fix/glm-5.4/`.

## 2026-12-12 — Remaining harness cost and latency at max reasoning effort

The user asked what else the current harness wastes on a large review at max reasoning effort, and asked that any fix stay domain-neutral rather than review-specific. Analysis only; no product code changed. Evidence: the stored receipts of task `94b13875` and its three children (09:01–09:26), the single-run replay under `.agentos/benchmarks/pr2-reasoning/glm-max-after-receipt-fix/`, and the current working tree including Stage 5. Read-only queries were used throughout.

Measured on the five-run review (25 min 11 s, 100 model calls, 5,007,533 input tokens, 146,878 output tokens):

- Model calls take 89–97% of each run's wall time. Output decodes at about 80–90 tokens per second, so generation is about 74% of the summed wall time and the wait for the first token about 21%. Tools, MCP and checkpoints are about 5%. The first-token wait did not follow cache hits on this provider (4.4 s at 64% hits, 4.7 s at 7%), so the Stage 5 cache repair should lower cost rather than wall time.
- In the 08:35 single-run replay, 57,442 of 62,806 output tokens were reasoning. Six calls each spent 7.4k–11k reasoning tokens for about 100–120 seconds, about 11 of its 13.4 minutes. The harness then stopped the run for lack of progress and requested the final answer at the same effort.

New findings in the current tree:

- In-process `task` subagents always run one at a time. `ToolBatch.slot` waits for every predecessor whenever a batch contains a call outside its read-only set, and `task` is not in that set. The framework's `task` description promises concurrent launches. All subagents also share one `EvidenceHarness` instance, whose turn counter and coverage state would mix if they overlapped.
- Reasoning effort is one value for every model call, including forced wrap-ups and the final synthesis. A per-turn effort override is not copied to isolated child runs.
- Distilled results pass through the 6,000-character evidence eviction. In the benchmark two subagent reports (48 and 60 lines) and a 69-line SKILL.md reached the model as 694-character previews, each costing an extra read turn. `query_saved_result` truncates to 6,045 characters, so a result over the limit is always evicted.
- The system prompt and tool schemas occupy about 14.5k tokens on every call, about 29% of the review's input. Each isolated child starts without the parent's saved evidence and made 12 MCP calls for the same pull request.
- Providers report `reasoning_tokens`, but `model_calls` keeps only the totals, so the workspace cannot show how much output is hidden reasoning.
- Smaller items: the `Delivered evidence` overview is appended to the last tool message and absent on the next request; resumed runs serialize read-only MCP batches; the 821-second run wrote a 24 MB thread checkpoint and 146 per-view save transactions; MCP calls never returned faster than 1.5 seconds in 348 samples.

Open work: the user chooses which items become changes. The live comparison after Stage 5 has still not run, and the Workers on 5184 need the current code before its effect can be measured.

## 2026-12-12 — Stop local services and review harness reliability

The user asked to stop the API and Workers and review the current harness from code, with particular attention to long runs and credible conclusions. Stopped the five identified Workers and the API on 5184. Verified the listener was gone. Read historical receipts and replayed local checkpoints without new provider calls. The [Codex review](HARNESS-REVIEW-CODEX-2026-12-12.md) documents reproducible completion, progress, coverage and compaction defects, plus the limits of the historical measurements. All 418 existing pytest cases passed across the initial run and a rerun of the two modules requiring local sockets. No product code changed. Fixes and the live Stage 5 comparison remain open.

## 2026-12-12 — Redesign or keep patching the harness

The user asked whether the harness should be redesigned because patching has become hard. A recommendation was given; nothing is decided and no code changed. It takes the [Codex review](HARNESS-REVIEW-CODEX-2026-12-12.md) into account.

Recommendation: do not rewrite the whole harness. Keep the execution substrate (store, leases, receipts, idempotency, checkpoint resume, MCP sessions, retries) and the Deep Agents/LangGraph loop, and rebuild the layer that decides what the model sees and how work is split. Both reviews found conceptual defects there rather than isolated bugs:

- Progress is judged from tool names and line counts. Fresh pages from two read tools were forced into synthesis as a `tool_cycle`, while failed lookups counted as evidence.
- A saved-result preview is counted as delivered source, and item views use coordinates that the gap calculation cannot reconcile.
- History clearing also runs on the tool-free final call, so the final answer is written after most raw evidence has left the context, and working notes are optional.
- At least six components rewrite each model request, compaction recognises message kinds by text prefixes, and three middlewares disable framework behaviour by occupying its slot.
- `task`, `delegate_contexts` and `delegate_to_agents` differ in isolation, budget, evidence access and concurrency.

Proposed scope, about 3k lines across seven files:

- An explicit evidence model: canonical result and item identifiers, with listed, delivered, currently visible and unavailable material tracked separately. Progress, gaps, compaction and the final request all read from it.
- One request composer as the only builder of the provider payload, with a stable prefix, instructions that are never evicted and guidance at the tail.
- One spawn path with isolation, evidence scope, budget and effort as parameters, handed to children when they are created.

Grounds for keeping the substrate: harness overhead was about 5% of wall time in the measured review. Suggested sequence: turn the reproduced defects into payload-level tests first, including the successful semantic compaction path; then build the evidence model and request composer against a frozen fixture with known facts and omissions; then unify spawning; and compare on the fixed PR #2 baseline at max effort. A rebuild cannot change decode speed or reasoning volume per turn at a given effort.

Open work: the user decides whether to proceed and on which scope. The truncated-answer defect (a length stop published as completed) is a small transport fix that does not depend on the decision. The post-Stage 5 baseline has to run first.

## 2026-12-12 — Verify active changes before redesign

The user asked whether to patch or redesign the harness and then requested verification of all four changes, archival of clean changes and a commit. Recommended retaining the existing execution infrastructure and incrementally redesigning evidence, progress, working memory and finalization. No redesign was started.

Only [reasoning configuration](openspec/changes/archive/2026-12-12-configure-reasoning-and-api-compatibility/verification.md) passed the integrated verification. Synced three requirements and six scenarios, published the casebook and archived it. The integrated working tree passed 419 backend tests with 91% coverage and 73 browser tests after asset version and test maintenance. The ordered-receipt, evidence-loop and harness v2 changes remain open with updated local reports. A successful query in a mixed read batch lacks a receipt, progress classification can stop fresh reads or reward failed lookups, and the saved-result prefix and compaction probes failed. The live comparison is still pending. Regular services stayed offline. The archive commit is documentation only because the execution and UI sources include unfinished changes.

## 2026-12-12 — Repair the three changes before redesign

The user requested fixes, verification, archival and a local commit before revisiting the architecture. Kept the everyday API and Workers stopped. Used isolated databases and temporary Workers.

The [ordered receipt change](openspec/changes/archive/2026-12-12-fix-tool-receipt-ordering-deadlock/verification.md) now covers structured lookups, child evidence, Skill reads and a second stall found during the live replay. The first isolated replay used a read-only PR credential that could not read repository contents. An invalid child brief was declined after a local write. LangGraph resumed only the interrupted action, but it waited for an already completed predecessor. The team reproduced this sequence with controlled responses, fixed it and confirmed that the write ran once. The original isolated run was stopped and its timings excluded from the matched comparison.

The [bounded evidence change](openspec/changes/archive/2026-12-12-bound-review-evidence-loops/verification.md) now treats changing pages as useful, maps delivered item windows to their source, distinguishes missed queries from matches and records length-limited model output as incomplete. Local Qwen found all three seeded discrepancies in each of two fixtures. The real PR has no exhaustive answer key. Keep the broader [code review](HARNESS-REVIEW-CODEX-2026-12-12.md) for the redesign discussion, especially retention of the evidence behind final claims.

The [harness v2 recheck](openspec/changes/archive/2026-12-12-upgrade-agent-harness-v2/verification.md) found a second live problem. A completed parent had received an invalid-tool message in place of two accepted reports. Discarded that recommendation. Restored the interrupted handler and withheld fresh delegation from subsequent model calls. A replacement Worker returned both short and paged answers. A controlled replay preserved both earlier reports in full.

The final read-only GLM-5.4 Max replay of PR #2 used 898,966 input tokens in 282.59 seconds, down from 5,007,533 in 1,511.02 seconds. It launched no children, so the difference also reflects work selection. A source check contradicted the report's main claim even though the replacement instruction was in the same tool result. The recommendation should not decide a merge. The redesign should address how to check consequential claims against evidence and how to measure omissions.

All three fixes passed the scoped checks and were archived. Published all three casebooks, verified byte equality, and confirmed nine valid main specs and no active changes. The final backend suite passed 434 tests with 92% coverage. The browser run passed 73 tests. The daily services stayed offline. The redesign remains a separate discussion.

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

## 2026-12-10 — Verify and archive Connections

Discovery now spins the refresh icon inside its button and shows the counts below after completion. Verification found untranslated OAuth fields in the Chinese form. The corrected form passed the desktop, phone and member regressions. The casebook and main HTTP MCP specification were synchronized before archiving. See the [verification report](openspec/changes/archive/2026-12-10-redesign-mcp-connections/verification.md) and [manual acceptance](testcases/redesign-mcp-connections.md).

## 2026-12-10 — Shared conversation colors and Agent model selection

The workspace shows the signed-in member's messages in pale green, teammates in pale blue and Agents in soft gray. Agent model changes use the fields supported by the serving API. The [manual casebook](testcases/refine-workspace-ui.md) includes shared-thread and model-switch acceptance steps.

## 2026-12-12 — Verify active changes before redesign

The user asked whether to patch or redesign the harness and then requested verification of all four changes, archival of clean changes and a commit. Recommended retaining the existing execution infrastructure and incrementally redesigning evidence, progress, working memory and finalization. No redesign was started.

Only [reasoning configuration](openspec/changes/archive/2026-12-12-configure-reasoning-and-api-compatibility/verification.md) passed the integrated verification. Synced three requirements and six scenarios, published the casebook and archived it. The integrated working tree passed 419 backend tests with 91% coverage and 73 browser tests after asset version and test maintenance. The ordered-receipt, evidence-loop and harness v2 changes remain open with updated local reports. A successful query in a mixed read batch lacks a receipt, progress classification can stop fresh reads or reward failed lookups, and the saved-result prefix and compaction probes failed. The live comparison is still pending. Regular services stayed offline. The archive commit is documentation only because the execution and UI sources include unfinished changes.

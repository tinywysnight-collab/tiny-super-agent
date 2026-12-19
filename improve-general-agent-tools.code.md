<!-- openspec-review-cycle:v1 {"body":"5677b1412463ccde3a808d2485e4ef41bca4da2101cf37005e2d864bf7caa209","branch":"release/baseline","change":"improve-general-agent-tools","done":true,"include":["README.md","docs/DATABASE.md","pyproject.toml","src/agentos","tests","uv.lock"],"mode":"code","round":3,"snapshot":"25bfb8b6c70bd447b04962faabcc852fe57f2d83c70598be42d57fdc379cfa15"} -->
# improve-general-agent-tools · 第 3/3 轮审查

2026-12-19T09:56:20+08:00 · release/baseline · code · 已于 2026-12-19T09:59:36+08:00 收到第三次交接，流程结束。下方保留末轮结论，交接后未再审查。

**结论 · 通过**

当前实现可以进入 OpenSpec Verify。第二轮留下的 4 个运行问题和 1 个测试问题均已复核关闭。此次检查没有发现阻止进入验证阶段的新问题。

## 本轮复核结果

| 编号 | 结论和证据 |
| --- | --- |
| GT-C9 | 已关闭。Chrome 中延迟送达第一条成功响应，期间为第二条草稿选择 `second.txt`。响应送达后正文和附件都保留，第二次提交只带新文件。[确认逻辑](src/agentos/static/workspace.js#L3465) 只移除已提交的附件。[浏览器回归](tests/acceptance_ui.py#L3659) 也覆盖新文件尚在上传的情况。 |
| GT-C10 | 已关闭。[恢复提交](src/agentos/static/workspace.js#L267) 会恢复推理强度。将默认 `low` 改为 `high` 后模拟丢失响应，分别使用 PNG 加 PDF 和纯文本。刷新后都保留 `high`，重试使用原请求 ID，均返回 200，每组数据库中只有一个任务。 |
| GT-C11 | 已关闭。[等待序号计算](src/agentos/context_tools.py#L1058) 从当前子轮次定位调用。实际 Worker 在同一次委派的两个子轮次复用 `repeat`，分别等待约 1 秒和 2 秒，共扣减 3 秒，产生两条回执。不同 ID 的对照组结果相同。[重放检查](tests/test_context_and_conversation_tools.py#L1610) 未增加额度消耗。 |
| GT-C12 | 已关闭。[保存等待记录](src/agentos/context_tools.py#L1250) 时保留了实际子模型轮次和调用 ID。两个子轮次的标识不同，均能匹配各自的调用。[数据库及线程回执断言](tests/test_context_and_conversation_tools.py#L1547) 通过。 |
| GT-C13 | 已关闭。[故障模拟器](tests/acceptance_ui.py#L3387) 放行非 POST 请求。注册后先触发工作区后台刷新，观察到 GET 返回 200，随后只中断了一次目标 POST。刷新重试的请求体未变，返回 200。 |

## 范围与限制

基线为 `release/baseline` 的 `284df325e5bd4edad945cdcb4fed151bba7261a8`，审查对象为第二次交接后的工作树。GT-C1 至 GT-C8 在第二轮已通过原场景复查。本轮只检查 GT-C9 至 GT-C13 和相关的附件恢复、账号切换、问答、等待接管及消息唤醒路径。

在 `agentos_test` 临时隔离 schema 上运行 6 个针对性测试，全部通过。另用 Chrome 和受控模型驱动的 Worker 独立复现上表中的关键步骤。审查方没有修改实现、测试或规格。本轮没有执行全仓测试、真实服务验收或正式 Verify。结论只适用于本轮审查时的代码。

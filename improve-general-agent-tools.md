<!-- openspec-review-cycle:v1 {"body":"412d19d31f36dac0f1443ef7133e9a733b68a22b9cbd1e4d7fc9ec712357594e","branch":"release/baseline","change":"improve-general-agent-tools","done":true,"include":[],"mode":"spec","round":3,"snapshot":"75e9811a4b8ccc371db8e4d13d27ed8640a3c2d1d4d8e98b214d09ba48bbfddc"} -->
# improve-general-agent-tools · 第 3/3 轮审查

2026-12-18T21:29:12+08:00 · release/baseline · spec · 已于 2026-12-18T21:33:44+08:00 收到第三次交接，流程结束。下方保留末轮结论，交接后未再审查。

**结论 · 通过**

本轮评估规格是否已具备进入 Apply 的条件。当前版本可以进入实现阶段，无须先补充规格。上一轮的 5 项问题均已在设计和验收方案中关闭，没有新增阻断项。

## 末轮复核

| 编号 | 结论与证据 |
| --- | --- |
| GT-R2 | [输入合并与消费规则](openspec/changes/improve-general-agent-tools/design.md#L134)统一覆盖运行中补充、普通回答、个人授权和标题确认。只有发起人、模型绑定和推理设置均相同的连续队首消息才可合并。回答按运行关系取输入，消费进度不能越过未处理消息。[GT-15](openspec/changes/improve-general-agent-tools/testcases.md#L382)要求切换 Worker 后由 Bea 自己执行排队的私有请求，Alex 的回答不携带该请求或后续说明。[GT-09](openspec/changes/improve-general-agent-tools/testcases.md#L234)覆盖模型变更后的附件。 |
| GT-R3 | [恢复流程](openspec/changes/improve-general-agent-tools/design.md#L151)保留已完成的工具写入，按新分支恢复。[导出规则](openspec/changes/improve-general-agent-tools/design.md#L124)要求先从已保存的文件变更恢复本轮工作副本，再执行尚未完成的导出。[GT-22](openspec/changes/improve-general-agent-tools/testcases.md#L559)明确中断点并比较下载文件与最终工作文件的 SHA-256。受控验证得到相同摘要。 |
| GT-R9 | [三类调用规则](openspec/changes/improve-general-agent-tools/design.md#L56)为已授权、尚未解锁的 MCP 操作保留恢复提示，拒绝其他未授权调用。与[解析器](src/agentos/deep_model.py#L285)和[发现中间件](src/agentos/deep_graph.py#L189)的职责一致。[GT-05](openspec/changes/improve-general-agent-tools/testcases.md#L141)验证当轮无远程调用、下一轮可用，[GT-21](openspec/changes/improve-general-agent-tools/testcases.md#L535)验证禁读时直接绑定。 |
| GT-R10 | [GT-06](openspec/changes/improve-general-agent-tools/testcases.md#L161)由管理员分别配置直接提问、委派提问和禁读场景。[GT-08](openspec/changes/improve-general-agent-tools/testcases.md#L210)用两条固定不同版本的线程核对旧文件路径冲突。[GT-21](openspec/changes/improve-general-agent-tools/testcases.md#L535)单独配置拥有委派权限的父 Agent。三组用例都能区分目标权限拒绝与未进入目标作用域。 |
| GT-R11 | [子 Agent 等待记录](openspec/changes/improve-general-agent-tools/design.md#L139)加入父模型轮次。[GT-16](openspec/changes/improve-general-agent-tools/testcases.md#L406)要求连续两轮复用同一个委派调用 ID，各预留五秒。第二次接管只恢复剩余时间，总预留仍为十秒。 |

GT-R1、GT-R4、GT-R5、GT-R6、GT-R7、GT-R8 在上一轮已关闭，本轮核对相关改动的直接影响后维持关闭。三轮累计 11 项发现均已在规格阶段关闭。

## 验证范围

- 基线为主工作区 `release/baseline@6e99f30ed515921b3c912efa25507b6ac56853ba`，审查对象为第二次交接后的 `improve-general-agent-tools` 规格快照 `75e9811a4b8c`。复核范围限定为上一轮遗留项及直接影响。
- 目标变更和全库 OpenSpec 严格校验通过，全库共 17 项。53 个场景标题均能在手工用例中找到。14 个针对性基线测试通过，覆盖排队消息、并行中断、个人授权、延迟解锁、重跑和预算。
- 在 `agentos_test` 的一次性隔离模式中使用真实 PostgreSQL 检查点、[仓库的分支克隆逻辑](src/agentos/deep_execution.py#L76)、Deep Agents 文件状态与模拟工具。补丁写入后、导出前中断，从待处理写入恢复文件变更，观察到一次补丁、一次进度和一次导出。导出与最终文件内容均为 `after`。另以 256 组输入组合核对队首合并和消费进度，以重复调用 ID 核对两次预留及一次重放。
- 上述检查验证了设计所依赖的框架行为与规则。产品实现、真实进程崩溃接管和完整界面验收留待后续阶段。本次审查未修改规格或产品，未执行 Fix 或 Apply。

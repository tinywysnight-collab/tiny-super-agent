# Watchdog V1 实现审查

2026-12-19 · 单轮只读审查 · `release/baseline` · `6e99f30..284df32`

**建议暂缓全面启用 `enforce`。** 有两种可复现的误停。需要先修复 WD-C1 和 WD-C2，再用受控 CI 轮询和更换目标的场景验证。对依赖长时间轮询的 Agent，现阶段可单独使用 `observe`。

## 发现

### P1 · WD-C1 · CI 仍在运行时可能被强制暂停

[工具事实采集](src/agentos/deep_graph.py#L1135)把大部分只读工具的结果当作不可变证据。[轮询识别](src/agentos/watchdog.py#L141)依赖工具名和顶层状态字段。[重复读取判断](src/agentos/watchdog.py#L716)会把未识别的动态查询升级为强制干预。

用同一个只读 `poll_ci_status` 查同一个 job，前六次返回等待中，第七次返回通过。返回 `{"status":"pending"}` 时，Agent 查到第七次并完成。返回 `{"check_runs":[{"status":"pending"}]}` 时，第六次就进入 `waiting`，根本没发出第七次查询。PR 评审即使没超时，也可能等不到 CI 结果。

建议分别记录工具是否只读、资源是否固定版本、是否允许轮询。未知的远程读只能触发建议，强制升级必须有稳定判据。在 [WD-07](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L106) 中加入顶层、嵌套和混合批次的固定状态响应，去掉每次变化的计数器。两种轮询都应到达通过状态，固定版本的重复读取仍应升级。

### P1 · WD-C2 · 换了目标仍因旧操作进入等待

[五轮窗口](src/agentos/watchdog.py#L695)能从历史中选出三次匹配，[后续升级](src/agentos/watchdog.py#L822)没有要求本轮也重复该操作。五次相同的有效空搜索后，第六次改搜另一个未挂载目录，先得到新目录的纠偏，随后仍被旧的 `repeat_read` 暂停。第六次只调用 `write_todos` 也会暂停。两种情况下预设的第七轮回答都没有机会发送。

建议用历史窗口识别首次问题，后续连续确认要求本轮也命中同一个目标和结果。规划操作可以保留原问题，但不能充当又一次重复读取。按[升级规则](openspec/changes/archive/2026-12-18-add-watchdog/design.md#L56)补三个对照，换目标和规划时应允许下一次回答，六次确实相同的读取仍须在第七次请求前暂停。

### P2 · WD-C3 · 完全一致的执行也被回放标为分歧

对六次相同搜索产生的原始执行记录按相同的 `enforce` 模式回放。[模型请求](src/agentos/deep_model.py#L1261)记录第 4 轮收到 nudge、第 6 轮收到 wrap-up。[回放](src/agentos/watchdog.py#L1309)却拿第 3 轮请求携带的动作和该轮结束后才产生的决定[做比较](src/agentos/watchdog.py#L1430)。结果覆盖标为 full，首次分歧却落在第 3 轮，之后的动作都被标为条件推演。

建议按同一次 Agent 调用内的决定和实际送达请求配对，暂停则核对已提交的等待事件。为 [WD-15](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L229) 补同模式回放无分歧、观察模式切换到强制模式才出现预期分歧的对照。

### P2 · WD-C4 · 相同的受阻委派被当作三份新证据

父 Agent 连续三次把完全相同的任务交给同一专家，每次都因同一目录缺失触发 `child_returned`。[提前返回文本](src/agentos/watchdog.py#L929)包含每次生成的决定和证据 ID，[父级](src/agentos/deep_graph.py#L910)使用完整文本[计算结果标签](src/agentos/watchdog.py#L470)。实测目标标签始终为 `t#1`，结果却依次为 `o#1`、`o#2`、`o#3`。父级没有识别到重复委派，可能持续消耗共享预算。

建议把可追溯的展示信息与用于判断进展的结构化结果分开。扩展 [WD-12](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L181)，三次等价受阻返回应产生 `repeat_delegation`，新证据或不同的任务应独立处理。

### P2 · WD-C5 · 租约已过期的运行仍计入干预

在有效租约下写入一次 nudge，令租约过期，暂不接管。[概览](src/agentos/observability_api.py#L275)、[指标](src/agentos/observability_api.py#L435)和 [Traces](src/agentos/trace_explorer.py#L64) 均仍显示 1，等[下一次接管](src/agentos/store.py#L2886)才降为 0。读取时没有区分未提交且租约已失效的尝试和仍然有效的运行。

建议统一筛选已提交的获胜尝试或持有有效租约的运行，任务聚合和「仅观测」的排除子查询也要用同一规则。在 [WD-16](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L243) 中分别验证有效、过期未接管、已接管和最终提交四个时点，保留有效的历史计费用量。

### P2 · WD-C6 · 写入追踪事件报错时，未发送的提示被记为已干预

[模型封装](src/agentos/deep_model.py#L821)先确认提示已发送，随后等待[写入 Watchdog 事件](src/agentos/telemetry.py#L854)，最后才[发起模型请求](src/agentos/deep_model.py#L888)。在首次 nudge 时模拟事件写入抛异常，任务失败，模型只收到前三次请求，运行摘要却记录了 1 次已执行的 nudge。该故障是受控注入，未在生产环境验证。

建议在实际发出请求时确认动作，保留重试去重与租约检查，分开记录写入失败和提示送达。扩展 [WD-11](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L166)，断言请求发出前写入失败时干预数为 0，真正发出后发生 503 并重试仍只计 1 次。

## 界面与新 Agent

- V1 建议保留[概览](src/agentos/static/observability.js#L119)、[任务筛选](src/agentos/static/trace_explorer.js#L209)和[线程恢复](src/agentos/static/workspace.js#L379)。概览卡片目前只展示数字。建议点击后打开权限范围内的对应明细。「当前等待」按当前问题类型筛选，「24 小时内暂停」按事件时间列出运行。直接组合「已暂停」和「最近 24 小时」会按入队时间筛选，且列表按任务分组，见 [WD-13](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L196)。
- 使用[创建接口](src/agentos/api.py#L215)新建 Agent，省略 `watchdog_mode` 后实测默认为 `inherit`。在六次相同的有效搜索中，默认 Worker 没有干预，`nudge` 提醒一次，`enforce` 提醒、要求收尾并暂停。新版本单独设置 `observe` 后，在强制模式的 Worker 上也只记录。外部程序若只暴露一次工具调用，内部的每个推理轮次对 Worker 不可见。
- V1 在 Worker 内部按运行[创建收集器](src/agentos/telemetry.py#L634)，用[内存中的工具结果](src/agentos/telemetry.py#L779)[判断进展](src/agentos/deep_graph.py#L406)。关闭外部导出，在测试中让普通 span 写入直接返回成功、保留运行摘要与检查点。模型和工具明细合计从 12 条降至 0 条，两组都在第 6 次重复后暂停。该测试没有禁用整个数据库，跳过写入也不是产品开关。缺少明细会影响追溯和回放。

## 审查范围与证据

依据[归档方案](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md)、规格、任务和用例检查 Watchdog 路径。排除同一提交内独立的 GitHub 状态功能。链接行号指向审查时的工作区。提交副本与含通用工具改动的工作区都复现上述六项问题。

- 在 `284df32` 的独立副本运行 `tests/test_watchdog.py`、`tests/test_watchdog_runtime.py`、`tests/test_watchdog_enforcement.py` 和 `tests/test_trace_explorer.py`，23 项通过。
- 另用受控模型响应、真实 Worker 图和 `agentos_test` 临时 schema 验证上述边界。20 次不同的有效空搜索加最终回答共 21 次模型调用，完成且没有干预。新 Agent 的四组模式验证在当前工作区执行。
- 本轮没有重跑十分钟实时时长验收、浏览器全套用例或外部模型。未修改产品代码、测试、Worker 配置或归档规格。

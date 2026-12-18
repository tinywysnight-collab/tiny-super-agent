<!-- openspec-review-cycle:v1 {"body":"c14a13bf664b77418de81e0929704efe92e67a08cfc68a3650ea31609d0f0def","branch":"release/baseline","change":"add-watchdog","done":true,"include":[],"mode":"spec","round":3,"snapshot":"6640ac1458acd24230b82366b0f4bad578455c4089169762739571102ffe1b8e"} -->
# add-watchdog · 第 3/3 轮审查

2026-12-18T19:21:05+08:00 · release/baseline · spec · 已于 2026-12-18T19:23:43+08:00 收到第三次交接，流程结束。下方保留末轮结论，交接后未再审查。

**结论 · 通过**

**审查阶段为 Apply 前的规格就绪性。当前方案已具备进入 Apply 的条件，本次未执行 Apply。**

第二轮遗留的 WD-R6 已关闭。WD-R1 至 WD-R5 的修订仍成立。本轮没有遗留条件，也没有新增阻断项。

## WD-R6 复核

[设计中的指标](openspec/changes/add-watchdog/design.md#L88)按最后一次 Watchdog 事件时间计算，[列表筛选](openspec/changes/add-watchdog/design.md#L92)按同一轮运行的入队时间和暂停记录筛选。这与[现有查询](src/agentos/trace_explorer.py#L58)和[同一运行匹配要求](openspec/changes/add-watchdog/specs/trace-explorer/spec.md#L34)一致。

按 [WD-13 数据](openspec/changes/add-watchdog/testcases.md#L201)复算，跨窗口任务的第一次运行在 25 小时前入队、1 小时前暂停。第二次运行在 35 分钟前入队，没有暂停。两次运行不能各满足一半条件。

| 检查项 | 复算结果 |
| --- | --- |
| 最近 24 小时发生暂停的运行 | 2，包括跨窗口暂停及当前等待 |
| Paused 加最近 24 小时 | 1，仅 12 分钟前入队的当前等待 |
| 清除时间及状态条件，仅保留 Paused | 4，其中 1 项等待、3 项已完成 |

[用例操作及预期](openspec/changes/add-watchdog/testcases.md#L207)已明确清除筛选再检查整月分区清理。12 个参考月的边界复算一致。清理后仍可用持久摘要查到 4 项是实施后的验收目标。

## 前两轮问题及检查范围

- WD-R1 的[接管用例](openspec/changes/add-watchdog/testcases.md#L253)保留两次尝试的有效计量，干预归属获胜尝试。WD-R2 的[重跑用例](openspec/changes/add-watchdog/testcases.md#L172)覆盖第 5、6 次调用后持久化的待执行决定和模式降级。WD-R3 的[子调用用例](openspec/changes/add-watchdog/testcases.md#L190)区分通用子调用继承和固定版本专家。
- WD-R4、WD-R5 的整月保留边界和[每次运行互斥计数](openspec/changes/add-watchdog/specs/observability/spec.md#L17)不受列表修订影响。观察、已干预、暂停三项指标各为 2。
- 基线为 `release/baseline` 的 `6e99f30` 和当前已同步的主规格。全量严格校验 17/17，16 个手工用例引用全部 47 个场景标题。现有 Trace Explorer、检查点重跑、上下文压缩和预算尾注测试共 13 项通过，数据库测试使用 `agentos_test` 独立临时 schema。

## 尚未实测的边界

[长评审场景](openspec/changes/add-watchdog/testcases.md#L35)明确单凭耗时、轮数或高输入量不得打断正常工作。Watchdog 尚未实现，未执行该场景或其他 Watchdog 端到端验收。基线测试不能证明实际误判率。上下文压缩后为比对而重读文件、剩余预算仅够原请求时追加提示，仍值得在实现时分别验证。

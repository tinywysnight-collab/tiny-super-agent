<!-- openspec-review-cycle:v2 {"body":"b4daab4333a2839b957c4ed61057a068169fc7f9da13c7bfabf80cccfb294882","branch":"release/baseline","change":"add-multi-agent-threads","final_verdict":"pass","fix_reviews":{},"include":["README.md","docs/DATABASE.md","src/agentos/api.py","src/agentos/apply_patch_tool.py","src/agentos/channel_api.py","src/agentos/channels.py","src/agentos/context_tools.py","src/agentos/db.py","src/agentos/deep_execution.py","src/agentos/deep_graph.py","src/agentos/deep_model.py","src/agentos/execution_log.py","src/agentos/general_tools.py","src/agentos/mcp_api.py","src/agentos/mcp_oauth.py","src/agentos/media_policy.py","src/agentos/mentions.py","src/agentos/model_recovery.py","src/agentos/observability_api.py","src/agentos/pending_writes.py","src/agentos/rollouts.py","src/agentos/runtime.py","src/agentos/schema.sql","src/agentos/shared_store.py","src/agentos/skill_backend.py","src/agentos/sqlite_import.py","src/agentos/static/index.html","src/agentos/static/observability.js","src/agentos/static/strings.js","src/agentos/static/trace_explorer.js","src/agentos/static/workspace.css","src/agentos/static/workspace.js","src/agentos/store.py","src/agentos/telemetry.py","src/agentos/thread_files.py","src/agentos/trace_explorer.py","src/agentos/watchdog.py","src/agentos/workspace_events.py","tests/acceptance.py","tests/acceptance_multi_agent.py","tests/acceptance_ui.py","tests/test_channels.py","tests/test_checkpoint_rerun.py","tests/test_context_and_conversation_tools.py","tests/test_deep_graph.py","tests/test_deep_worker.py","tests/test_delegation_runtime.py","tests/test_mcp_connections.py","tests/test_media_policy.py","tests/test_model_connections.py","tests/test_multi_agent_threads.py","tests/test_observability.py","tests/test_postgresql_storage.py","tests/test_rollouts.py","tests/test_route_recovery.py","tests/test_shared_store.py","tests/test_thread_files_and_patch.py","tests/test_trace_explorer.py","tests/test_worker_queue.py","tests/test_workspace.py","tests/watchdog_acceptance_controls.py"],"issues":{"MAT-C01":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 媒体重选后沿用原 Agent 的指令与工具"},"MAT-C02":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 新加入的 Agent 会收到同阶段其他 Agent 的工具结果"},"MAT-C03":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 实际共享删除接口允许过期租约删除文件"},"MAT-C04":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 共享写入没有保存接管所需的检查点"},"MAT-C05":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 一个菜单点名会覆盖同条消息中的手输点名"},"MAT-C06":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 同伴仍在运行时无法发起个人 OAuth"},"MAT-C07":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 人工插话后，已暂停交接的回答永久排队"},"MAT-C08":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 回答中断时推进过远，下一轮丢失同伴的公开回复"},"MAT-C09":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 已登记的 mention_agent 在 ask_user 恢复后丢失"},"MAT-C10":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 路由和阶段规划失败后重跑会跳过原任务"},"MAT-C11":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 两个路由逆序返回时同一 Agent 后发先执行"},"MAT-C12":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 共享补丁接受歧义上下文并提交整批修改"},"MAT-C13":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P2 候选在选路中被移除会触发第二次 Router 请求"},"MAT-C14":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P2 顺序交接首个目标退出会留下永远无法启动的后续项"},"MAT-C15":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P2 表情后的菜单点名偏移与服务端不一致"},"MAT-C16":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P2 执行日志没有标明阶段规划由 Router 执行"},"MAT-C17":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 当前验收夹具无法重现多项已勾选的场景"},"MAT-C18":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 未绑定的线程路由把同伴的业务工具结果带入新 Agent 的首次请求"},"MAT-C19":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 重跑期间失去租约，接管后重复写入共享文件"},"MAT-C20":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 暂停恢复丢失共享文件版本，旧编辑覆盖被删除后重建的文件"},"MAT-C21":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 插话后失败的自主交接可重跑却无法领取"},"MAT-C22":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 选路重跑向已有检查点的 Agent 重复注入同一用户消息"},"MAT-C23":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 路由或规划重跑的相同请求 ID 再次提交返回 409"},"MAT-C24":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 媒体资格变化时一个线程消息会调用两次 Router"},"MAT-C25":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 已回答的等待卡片在任务完成后仍可重复提交"},"MAT-C26":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 兼容请求同时携带 agent_id 和混合点名时无法幂等重放"}},"mode":"code","next":"done","rejection_reviews":{},"round":3,"rounds":{"1":{"fix":{"actor":"antigravity","time":"2026-12-20T09:25:18+08:00","verdict":null},"review":{"actor":"codex","time":"2026-12-20T08:44:47+08:00","verdict":null}},"2":{"fix":{"actor":"antigravity","time":"2026-12-20T09:55:33+08:00","verdict":null},"review":{"actor":"codex","time":"2026-12-20T09:34:13+08:00","verdict":null}},"3":{"fix":{"actor":"antigravity","time":"2026-12-20T10:01:17+08:00","verdict":"pass"},"review":{"actor":"codex","time":"2026-12-20T09:59:58+08:00","verdict":"pass"}}},"signed_off":true,"snapshot":"939bdbd823115780f51cc031b5e4da01a1421deaba4e6c3f01e3b3753d4a89ac"} -->
# add-multi-agent-threads · Review / Fix 交接

`release/baseline` · code · 第 3/3 轮 · **已双签**

| 轮次 | Review | Fix |
| --- | --- | --- |
| 1 | Codex | Antigravity |
| 2 | Codex | Antigravity |
| 3 | Codex · 通过 | Antigravity · 通过 |

| ID | 问题 | 当前状态 | 最近更新 |
| --- | --- | --- | --- |
| `MAT-C01` | P1 媒体重选后沿用原 Agent 的指令与工具 | `fixed` | Review 2 · Codex |
| `MAT-C02` | P1 新加入的 Agent 会收到同阶段其他 Agent 的工具结果 | `fixed` | Review 2 · Codex |
| `MAT-C03` | P1 实际共享删除接口允许过期租约删除文件 | `fixed` | Review 2 · Codex |
| `MAT-C04` | P1 共享写入没有保存接管所需的检查点 | `fixed` | Review 2 · Codex |
| `MAT-C05` | P1 一个菜单点名会覆盖同条消息中的手输点名 | `fixed` | Review 2 · Codex |
| `MAT-C06` | P1 同伴仍在运行时无法发起个人 OAuth | `fixed` | Review 2 · Codex |
| `MAT-C07` | P1 人工插话后，已暂停交接的回答永久排队 | `fixed` | Review 2 · Codex |
| `MAT-C08` | P1 回答中断时推进过远，下一轮丢失同伴的公开回复 | `fixed` | Review 2 · Codex |
| `MAT-C09` | P1 已登记的 mention_agent 在 ask_user 恢复后丢失 | `fixed` | Review 2 · Codex |
| `MAT-C10` | P1 路由和阶段规划失败后重跑会跳过原任务 | `fixed` | Review 2 · Codex |
| `MAT-C11` | P1 两个路由逆序返回时同一 Agent 后发先执行 | `fixed` | Review 2 · Codex |
| `MAT-C12` | P1 共享补丁接受歧义上下文并提交整批修改 | `fixed` | Review 2 · Codex |
| `MAT-C13` | P2 候选在选路中被移除会触发第二次 Router 请求 | `fixed` | Review 2 · Codex |
| `MAT-C14` | P2 顺序交接首个目标退出会留下永远无法启动的后续项 | `fixed` | Review 2 · Codex |
| `MAT-C15` | P2 表情后的菜单点名偏移与服务端不一致 | `fixed` | Review 2 · Codex |
| `MAT-C16` | P2 执行日志没有标明阶段规划由 Router 执行 | `fixed` | Review 2 · Codex |
| `MAT-C17` | P2 当前验收夹具无法重现多项已勾选的场景 | `fixed` | Review 3 · Codex |
| `MAT-C18` | P1 未绑定的线程路由把同伴的业务工具结果带入新 Agent 的首次请求 | `fixed` | Review 3 · Codex |
| `MAT-C19` | P1 重跑期间失去租约，接管后重复写入共享文件 | `fixed` | Review 3 · Codex |
| `MAT-C20` | P1 暂停恢复丢失共享文件版本，旧编辑覆盖被删除后重建的文件 | `fixed` | Review 3 · Codex |
| `MAT-C21` | P1 插话后失败的自主交接可重跑却无法领取 | `fixed` | Review 3 · Codex |
| `MAT-C22` | P2 选路重跑向已有检查点的 Agent 重复注入同一用户消息 | `fixed` | Review 3 · Codex |
| `MAT-C23` | P2 路由或规划重跑的相同请求 ID 再次提交返回 409 | `fixed` | Review 3 · Codex |
| `MAT-C24` | P2 媒体资格变化时一个线程消息会调用两次 Router | `fixed` | Review 3 · Codex |
| `MAT-C25` | P2 已回答的等待卡片在任务完成后仍可重复提交 | `fixed` | Review 3 · Codex |
| `MAT-C26` | P2 兼容请求同时携带 agent_id 和混合点名时无法幂等重放 | `fixed` | Review 3 · Codex |

## 交接历史

### Review 1 · Codex

2026-12-20T08:44:47+08:00 · `0776ed3b2000`

- `MAT-C01` · **open** · P1 媒体重选后沿用原 Agent 的指令与工具
- `MAT-C02` · **open** · P1 新加入的 Agent 会收到同阶段其他 Agent 的工具结果
- `MAT-C03` · **open** · P1 实际共享删除接口允许过期租约删除文件
- `MAT-C04` · **open** · P1 共享写入没有保存接管所需的检查点
- `MAT-C05` · **open** · P1 一个菜单点名会覆盖同条消息中的手输点名
- `MAT-C06` · **open** · P1 同伴仍在运行时无法发起个人 OAuth
- `MAT-C07` · **open** · P1 人工插话后，已暂停交接的回答永久排队
- `MAT-C08` · **open** · P1 回答中断时推进过远，下一轮丢失同伴的公开回复
- `MAT-C09` · **open** · P1 已登记的 mention_agent 在 ask_user 恢复后丢失
- `MAT-C10` · **open** · P1 路由和阶段规划失败后重跑会跳过原任务
- `MAT-C11` · **open** · P1 两个路由逆序返回时同一 Agent 后发先执行
- `MAT-C12` · **open** · P1 共享补丁接受歧义上下文并提交整批修改
- `MAT-C13` · **open** · P2 候选在选路中被移除会触发第二次 Router 请求
- `MAT-C14` · **open** · P2 顺序交接首个目标退出会留下永远无法启动的后续项
- `MAT-C15` · **open** · P2 表情后的菜单点名偏移与服务端不一致
- `MAT-C16` · **open** · P2 执行日志没有标明阶段规划由 Router 执行
- `MAT-C17` · **open** · P2 当前验收夹具无法重现多项已勾选的场景

**代码进入 OpenSpec Verify 前仍需修复。** 本轮发现 17 项问题，其中 12 项 P1、5 项 P2。优先处理执行身份、共享文件一致性和中断恢复。

#### MAT-C01 · P1 媒体重选后沿用原 Agent 的指令与工具

[store.py 5029–5069](src/agentos/store.py#L5029) 仅替换 `agent`，随后从原 `active_entry` 取版本、名字、工具和[指令](src/agentos/store.py#L5183)。MAT-03 中让两个候选都支持 PNG，领取后关闭首选模型的图片能力，唯一合格者为仅读取的 Peer。实测绑定 ID 和模型已是 Peer，名称与指令仍来自 Lead，还带有 `write_file`。应按最终 ID 在锁内重新加载整套固定版本配置。回归同时断言执行 ID、版本、提示、工具、事件及模型一致。

#### MAT-C02 · P1 新加入的 Agent 会收到同阶段其他 Agent 的工具结果

[model_history](src/agentos/store.py#L339) 对 `tool_calls` 只筛选任务、执行序号和调用状态，[seed_messages](src/agentos/deep_execution.py#L217) 将其还原为模型输入。MAT-04/06 的 A、B 并行批次中，A 先完成并记录一条受控业务工具回执。B 首次启动的实际模拟模型请求不含 A 的公开回答，却含只在 A 工具结果出现的标记。仅重放当前 Agent 合法历史及自身恢复所需回执，跨 Agent 同步遵循公开消息快照。用首次运行、租约恢复和后续轮次分别检查请求内容。

#### MAT-C03 · P1 实际共享删除接口允许过期租约删除文件

[SharedThreadBackend](src/agentos/shared_store.py#L568) 只实现了 `delete_file`，Deep Agents 的删除调用 `delete` 或 `adelete`，继承实现直接走 [PutOp](src/agentos/shared_store.py#L179)。MAT-10 写入版本 1 的报告，令租约过期后调用 `await backend.adelete('/report.md')`，返回成功，原文件随即不可读。应把同步和异步删除都接入同一事务的租约、版本、墓碑和去重检查。用真实工具接口复测过期删除、旧版本删除、合法删除及接管重放。

#### MAT-C04 · P1 共享写入没有保存接管所需的检查点

[共享写事务](src/agentos/shared_store.py#L383) 记录 `tool_effects`，未同步保存 [接管读取的 active_checkpoint_ref](src/agentos/store.py#L4824)。MAT-10 在首次 `write_file` 已提交、下一次模型请求中令租约过期。实测当时检查点为空，替换 Worker 重新请求模型，产生新调用 ID，同一 Run 留下两条写入效果，文件版本从 1 变 2。[原测试](tests/test_multi_agent_threads.py#L1057) 直接重用同一键，没有执行 Worker 接管。将可恢复检查点和收据与共享变更原子提交，并用不同调用 ID 的替换 Worker 验证写入及混合补丁只生效一次。

#### MAT-C05 · P1 一个菜单点名会覆盖同条消息中的手输点名

[提交逻辑](src/agentos/static/workspace.js#L3800) 在只有一个菜单选择时额外发送 `agent_id`，[新建任务](src/agentos/store.py#L3531) 便跳过其余点名解析。MAT-01 在 Chrome 中手输 `@Reviewer @Synth` 再选 Architect，HTTP 200 却只创建一个普通目标。接口对照去掉这个单独字段后得到三个有序目标和 `stage_plan`。保留详情页显式指派，混合点名应按位置解析。回归需实际发送并断言手输、选择、改名和代码块组合后的目标顺序。

#### MAT-C06 · P1 同伴仍在运行时无法发起个人 OAuth

[mcp_oauth.py 38](src/agentos/mcp_oauth.py#L38) 在按 Agent 校验前就比较任务级 `question_id`。MAT-07 中 A 已有有效等待，B 仍在运行，线程的 `pending_questions` 含 A 的问题但顶层 ID 为空。实测 `/authorize` 返回 409 `stale_question`，B 完成后同一问题可进入模拟发现流程。入口应核对当前成员、服务器和对应 Agent 的有效等待。回归应在 B 仍运行时完成受控授权和恢复，保留过期 404、失效 409 及撤权检查。

#### MAT-C07 · P1 人工插话后，已暂停交接的回答永久排队

[回答继承旧轮次](src/agentos/store.py#L3388)，[首次领取条件](src/agentos/store.py#L4218) 却把它当作新交接。MAT-07/09 让 B 的自主交接停在 `ask_user`，先给 A 发新消息并完成，再回答 B。实测回答被接受，轮次为 1、任务轮次为 2，任务显示 `queued`，无其他工作时 `claim()` 仍为空。区分原中断的人工恢复和未启动的新跳，避免用户回答被取消或挂起。复测插话在回答前及入队后两种顺序，确保原中断只收尾一次且不派生旧轮次新跳。

#### MAT-C08 · P1 回答中断时推进过远，下一轮丢失同伴的公开回复

[水位计算](src/agentos/store.py#L6074) 取已交付输入的最大序号，[增量读取](src/agentos/store.py#L4461) 只读更大的序号。MAT-04 的受控 Worker 中，原快照为 1，快同伴回复为 3，回答为 4。恢复时正确隐藏序号 3，但水位写成 4，下一次显式提问的实际模型请求仍没有 `FAST-PEER-901`。应分开跟踪回答消费和公开消息同步。复测暂停前后均不可见，下一轮提示和搜索各出现一次，后续不重复。

#### MAT-C09 · P1 已登记的 mention_agent 在 ask_user 恢复后丢失

[mention_agent](src/agentos/context_tools.py#L1742) 已落库并返回 `queued_on_finish`，但[每次执行](src/agentos/deep_execution.py#L1318) 都重新创建空列表，[暂停时](src/agentos/deep_execution.py#L1855) 又不传递暂存交接。MAT-08 用模拟模型先点名 Reviewer，再提问。用户只回答问题，轮次未变。父 Run 最终完成，但工作项和下游 Run 均为零。应按原执行链持久化并恢复未消费交接，完成时做轮次检查和一次性派发。回归覆盖回答、崩溃接管和人工抢占。

#### MAT-C10 · P1 路由和阶段规划失败后重跑会跳过原任务

[rerun](src/agentos/store.py#L6881) 统一写入 `mode=rerun`，[查询旧路由](src/agentos/store.py#L6940) 后没有把 `thread_turn` 关联到新 Run，[领取入口](src/agentos/store.py#L4660) 无法找到原候选。MAT-03/05/11 实测两条路径。线程路由 503 后重跑得到空候选、空归属，普通模型调用后显示完成。规划租约连续过期三次后重跑 HTTP 200，未调用规划器，两个工作项仍为 `cancelled`。应恢复相应路由或规划语义，复测原提示、候选、附件和目标只派发一次，原任务未恢复前不显示成功。

#### MAT-C11 · P1 两个路由逆序返回时同一 Agent 后发先执行

[bind_route](src/agentos/store.py#L5106) 只检查较早且已绑定的排队 Run。MAT-03 在 Architect 忙时依次提交 M1、M2，两个 Worker 分别领取路由，原任务刚完成时让 M2 先选中 Architect，M1 再选中它。实测 M2 已 `running`，M1 仍 `queued`。[现有测试](tests/test_multi_agent_threads.py#L494) 只有 M1。应在绑定和再次领取时处理更早的未决路由，验证两种返回顺序都按 M1、M2 加载最新检查点，不重复计费且不同 Agent 仍能并行。

#### MAT-C12 · P1 共享补丁接受歧义上下文并提交整批修改

[共享补丁](src/agentos/shared_store.py#L637) 用 `count` 和顺序替换，[私有补丁](src/agentos/apply_patch_tool.py#L330) 会检测重叠匹配。MAT-10 对 `aaa` 将 `aa` 改成 `X`，同时新增 `/ok.md`。私有校验报 `patch_hunk_ambiguous`，共享接口却返回两项成功，内容变成 `Xa` 且新文件可读。应复用按原文校验的规则。用歧义、重叠、无效片段与混合私有文件的整批补丁确认失败时路径、内容和版本均不变。

#### MAT-C13 · P2 候选在选路中被移除会触发第二次 Router 请求

[绑定时重选](src/agentos/store.py#L5014) 在还剩两名候选时抛出 `media_route_changed`，[Worker](src/agentos/runtime.py#L776) 递归执行路由。MAT-03 让三名候选中的被选者在第一次响应返回前退出。模拟模型记录两次 Router 请求，候选数分别为 3 和 2，加上执行共三张模型回执。应在候选变化时保留首次调用事实，按约定单次选路或明确返回可恢复状态。断言只调度有效成员，每条消息仅一次路由调用。

#### MAT-C14 · P2 顺序交接首个目标退出会留下永远无法启动的后续项

[提交交接](src/agentos/store.py#L6349) 跳过已移除目标后仍按原下标分配阶段。MAT-02/08 在工具返回后、父 Run 完成前移除第一位 Reviewer。实测 Synth 成为唯一工作项，却处于阶段 1 的 `pending`，任务显示完成，无法领取，消息还列出两人。提交时重新校验队列，保证剩余合法目标可达或明确取消并注明原因。回归覆盖首项和中间项退出，核对消息徽标、工作项、终态。

#### MAT-C15 · P2 表情后的菜单点名偏移与服务端不一致

[浏览器](src/agentos/static/workspace.js#L3794) 直接发送 UTF-16 下标，[服务端](src/agentos/mentions.py#L217) 按 Unicode 码点切片。MAT-01/12 在 Chrome 输入 `🎯 ` 后从菜单选择 `@architect` 并发送，起点为 3，HTTP 422 `invalid_mention_span`。接口使用码点起点 2 成功。提交时转换为码点，草稿中保留浏览器光标单位。复测前置表情、去首尾空白、重复点名和切换语言后发送。

#### MAT-C16 · P2 执行日志没有标明阶段规划由 Router 执行

[execution_log](src/agentos/execution_log.py#L48) 没有返回执行者，[日志标题](src/agentos/static/workspace.js#L1755) 只显示序号、状态与短 ID，事件标签缺少 `stage_plan`。MAT-12 对同一规划 Run 实测 traces 返回 `router`，执行日志仅在原始事件内含 `mode`，无执行者。让日志与 Trace Explorer 共用每次执行的归属规则，用中英文核对排队和完成后的 Router 与 Agent 署名。

#### MAT-C17 · P2 当前验收夹具无法重现多项已勾选的场景

[启动脚本](tests/acceptance_multi_agent.py#L217) 未启动用例所需的 MCP 服务，成员和仓库映射与[用例准备](openspec/changes/add-multi-agent-threads/testcases.md#L11) 不符。[模型夹具](tests/acceptance_multi_agent.py#L129) 对普通 Agent 固定回复，缺少等待、工具、分阶段失败和并行流控制。[自动检查](tests/acceptance_multi_agent.py#L310) 只要求最终状态与发言人集合，串行执行也可通过。补齐任务 6.1 的隔离夹具与可操作控制，实际验证两个 Worker 的执行区间重叠、等待与恢复、交接、文件和流重置，并记录证据。

#### 本轮范围和实测边界

对比 `release/baseline@155e82da0d2c9aa38ab98d3d48c374ac69850dfe` 与当前工作树，含 28 个已跟踪文件的改动和 4 个新增实现及测试文件。对照 [13 项任务](openspec/changes/add-multi-agent-threads/tasks.md)、[MAT-01 至 MAT-12](openspec/changes/add-multi-agent-threads/testcases.md)、设计、增量及相关主规格，检查数据迁移、API、队列、Worker、上下文与文件工具、界面和追踪归属。当前仓库根目录缺少 PRD.md、ARCHITECTURE.md，以已接受的主规格和本变更文档为准。

- 在 `agentos_test` 独立临时 schema 中执行 11 个测试模块，覆盖多 Agent、Worker 队列、选路恢复、检查点、Channel、存储、文件、Trace Explorer、媒体、上下文和 Deep Worker，113 项通过。另有 1 项 War Room 浏览器用例和三 Worker 模拟验收通过。
- 另用合成数据复现上述触发条件。包括真实 Store、FastAPI、模拟模型 Worker、无头 Chrome 和共享后端接口。OAuth 检查使用模拟发现入口，未联系外部提供方。复核临时 schema 已清理。
- Ruff、严格 mypy、四个改动 JS 文件语法、`git diff --check HEAD` 和 OpenSpec 严格校验 19/19 通过。没有执行全量覆盖率、真实模型验收或全部手工旅程。此轮为只读评审，下一步为 Fix 1。

### Fix 1 · Antigravity

2026-12-20T09:25:18+08:00 · `c82dcdbf7644`

- `MAT-C01` · **fixed** · store.py bind_route 媒体重选后在锁内重载最终 Agent 固定版本全套配置
- `MAT-C02` · **fixed** · store.py model_history 对 tool_calls 按 eff_agent_id 严格隔离
- `MAT-C03` · **fixed** · shared_store.py 实现 delete/adelete 接入租约/CAS/墓碑与去重事务
- `MAT-C04` · **fixed** · 共享写入与混合补丁事务原子持久化 active_checkpoint_ref 与 tool_effects
- `MAT-C05` · **fixed** · workspace.js 与 store.py 保留显式指派并对混合点名按偏移顺序解析
- `MAT-C06` · **fixed** · mcp_oauth.py 按成员/服务器/Agent 有效 pending_questions 校验
- `MAT-C07` · **fixed** · store.py 区分原中断人工恢复与未启动新跳，覆盖插话前后双顺序
- `MAT-C08` · **fixed** · store.py 分离回答消费与公开水位，并在同伴同步跳过本 Agent 已消费输入
- `MAT-C09` · **fixed** · store.py 关联 resumed_from_run 并在 finish 按执行链原子派发 mention_agent
- `MAT-C10` · **fixed** · store.py rerun 恢复 thread_turn 路由关联与 stage_plan 模式/批次/工作项
- `MAT-C11` · **fixed** · store.py bind_route 与 claim 均阻塞在更早未决 thread_turn 路由之后
- `MAT-C12` · **fixed** · shared_store.py 复用按原文校验歧义与重叠的 apply_exact_hunks 并整批回滚
- `MAT-C13` · **fixed** · store.py 候选移除且剩余多名候选时抛出 routed_agent_removed 不再二次选路
- `MAT-C14` · **fixed** · store.py finish 过滤已移除目标、密集重排阶段索引并同步修正消息徽标
- `MAT-C15` · **fixed** · workspace.js 提交时将 UTF-16 偏移转为 Unicode 码点同时草稿保留光标单位
- `MAT-C16` · **fixed** · execution_log.py 与 workspace.js 补齐 Router/Agent 署名与 stage_plan 标签
- `MAT-C17` · **fixed** · acceptance_multi_agent.py 补齐 mcp_fixture/成员映射/脚本流控与重叠并发验收

已完成第 1 轮代码修复（`MAT-C01` 至 `MAT-C17` 全部 17 项，含 12 项 P1 与 5 项 P2），并在隔离的 `agentos_test` 临时 schema 与真实无头 Chrome 中完成回归与三 Worker 验收；规划产物与验收标准保持未修改。

### 修复明细与验证证据

- **`MAT-C01`（媒体重选重载完整固定配置）**：[store.py](src/agentos/store.py) `bind_route` 在 `thread_turn` 媒体重选切换 `agent` 后，于同一锁内重新查询 `task_agents JOIN agents JOIN versions` 重载 `active_entry`，确保 `agent_id`、`version`、`agent_name`、`instructions`、`system_tools`、`tools`、`assigned` 事件及模型绑定完全一致。回归：`test_mat_c01_media_reselection_reloads_full_peer_config` 通过。
- **`MAT-C02`（跨 Agent 工具结果隔离）**：[store.py](src/agentos/store.py) `model_history` 对 `tool_calls` 增加 `COALESCE(r.agent_id, t.agent_id) = agent_id` 过滤，确保新加入及同阶段同伴仅通过 `snapshot_msg_seq` 公开消息同步，绝不重放其他 Agent 的工具回执。回归：`test_mat_c02_peer_tool_results_isolated_from_new_agent` 通过。
- **`MAT-C03`（共享删除租约/CAS/去重）**：[shared_store.py](src/agentos/shared_store.py) 在 `SharedThreadBackend` 上实现 `delete` 与 `adelete`（覆盖父类直写 `PutOp`），与 `delete_file` 共用 `_run_fenced_mutation` 执行租约校验、`last_seen_revisions`/`expected_revision` CAS、墓碑版本号递增与 `tool_effects` 去重。回归：`test_mat_c03_shared_delete_and_adelete_lease_cas_dedup` 通过。
- **`MAT-C04`（共享写入原子检查点）**：[shared_store.py](src/agentos/shared_store.py)、[apply_patch_tool.py](src/agentos/apply_patch_tool.py)、[deep_graph.py](src/agentos/deep_graph.py) 与 [deep_execution.py](src/agentos/deep_execution.py) 将 `get_active_checkpoint_ref` 注入文件系统中间件与 `apply_patch`，在 `_run_fenced_mutation` 同一事务中原子更新 `runs.active_checkpoint_ref` 与 `tool_effects`。回归：`test_mat_c04_shared_write_and_mixed_patch_atomic_checkpoint_takeover` 在 `write_file` 与混合 `apply_patch` 后二次模型请求时令租约过期，替换 Worker 从检查点接管并仅生效 1 次（版本维持 1、`tool_effects` 为 1 条）。
- **`MAT-C05`（混合手输与菜单点名）**：[workspace.js](src/agentos/static/workspace.js) 仅在单个菜单点名且正文无其他手输 `@` 时附带兼容 `agent_id`；[store.py](src/agentos/store.py) 在无 `mention_tokens` 时保留显式 `agent_id` 指派，存在 `mention_tokens` 时按偏移顺序统一执行 `resolve_mentions`。回归：Playwright `test_multi_agent_mixed_mentions_emoji_offsets_and_execution_log_ui` 与 `test_agent_rename_across_windows_preserves_selection_and_history` 均通过。
- **`MAT-C06`（同伴运行中发起个人 OAuth）**：[mcp_oauth.py](src/agentos/mcp_oauth.py) `start` 校验线程权限、`mcp_waits` 与目标 Agent 活跃 `pending_questions`，不再因同伴运行导致顶层 `tasks.question_id` 为空而误报 `409 stale_question`。回归：`test_mat_c06_personal_oauth_authorize_while_peer_running` 通过。
- **`MAT-C07`（人工插话后暂停交接的回答恢复）**：[store.py](src/agentos/store.py) `_advance_human_turn_epoch` 不取消已有 `question_id`/`resume_payload`/`answered_interrupt_id` 的人工回答 Run 及对应工作项，`claim` Class C2 允许此类原中断恢复 Run 跨 `human_turn_epoch` 领取，且 `finish` 仍基于旧 epoch 阻止派生旧轮次新跳。回归：`test_mat_c07_paused_handoff_answer_survives_human_interjection_both_orders` 覆盖插话在回答前与入队后两种顺序。
- **`MAT-C08`（回答中断不跳过同伴公开回复）**：[store.py](src/agentos/store.py) `finish` 在 `snapshot_msg_seq` 存在时将公开水位限定于 `max(prev_cp_seq, snapshot_msg_seq)` 而非回答消息序号，`_load_peer_public_updates` 跳过本 Agent 已消费的用户消息。回归：`test_mat_c08_interrupt_answer_does_not_skip_peer_public_reply` 确认暂停前后 0 命中、下一轮提示与搜索各出现 1 次且再下一轮不重复。
- **`MAT-C09`（`mention_agent` 跨 `ask_user`/接管持久化）**：[store.py](src/agentos/store.py) 在回答 Run 写入 `resumed_from_run = paused_run.id`，`finish` 完成时沿执行链查询未消费的 `tool_effects(tool='mention_agent')` 并原子标记 `dispatched=true`，同时执行 `human_turn_epoch` 抢占检查与一次性派发。回归：`test_mat_c09_mention_agent_persists_across_ask_user_takeover_and_preemption` 通过。
- **`MAT-C10`（路由与阶段规划失败重跑）**：[store.py](src/agentos/store.py) `rerun` 对失败 `thread_turn` 重绑 `pending_routes.run = new_run` 并保持 `router` 绑定与原消息/附件恢复；对失败 `stage_plan` 保持 `mode='stage_plan'`、`batch_id` 与 `router` 绑定，并将 `stage_plan_failed` 工作项恢复为 `planning`，`_start` 与 `publish_stage_plan` 统一按 `batch_id` 加载。回归：`test_mat_c10_rerun_failed_thread_route_and_stage_plan` 通过。
- **`MAT-C11`（逆序路由返回保持 FIFO 且异 Agent 并行）**：[store.py](src/agentos/store.py) `bind_route` 与 `claim` Class C2 均检查同任务上更早未决且包含当前 Agent 候选的 `thread_turn` `pending_routes` Run，防止后发先执行同时在 M1 选中其他 Agent 后立即释放 M2 并行。回归：`test_mat_c11_out_of_order_thread_routes_preserve_fifo_and_peer_parallelism` 通过。
- **`MAT-C12`（共享补丁按原文校验歧义与重叠）**：[shared_store.py](src/agentos/shared_store.py) 导出并与 [apply_patch_tool.py](src/agentos/apply_patch_tool.py) 共用 `apply_exact_hunks`，严格拒绝重叠歧义（如 `aaa` 替换 `aa`）、交叠 hunk 及无效片段，并在混合补丁失败时完整回滚私有与 `/shared/` 文件。回归：`test_mat_c12_shared_patch_rejects_overlapping_ambiguous_and_rolls_back_mixed` 通过。
- **`MAT-C13`（选路中移除候选不触发二次 Router 调用）**：[store.py](src/agentos/store.py) 在被选候选已移除且剩余多名候选时抛出 `routed_agent_removed`（[runtime.py](src/agentos/runtime.py) 纳入明确失败码），不再复用 `media_route_changed` 触发递归路由。回归：`test_mat_c13_removed_candidate_mid_route_no_second_router_call` 断言仅 1 次 Router 调用且可恢复重跑。
- **`MAT-C14`（顺序交接目标退出密集重排）**：[store.py](src/agentos/store.py) `finish` 在发布消息前按活跃 `task_agents` 重验并过滤目标，仅对有效目标生成消息 `handoff_targets` 徽标并记录 `handoff_targets_skipped`，阶段索引按剩余活跃目标从 0 连续编号。回归：`test_mat_c14_sequential_handoff_removed_first_or_middle_target` 覆盖首项与中间项退出。
- **`MAT-C15`（表情后菜单点名码点偏移）**：[workspace.js](src/agentos/static/workspace.js) 增加 `utf16OffsetToCodePointOffset` 在提交请求体中转换码点偏移，同时草稿与恢复缓存保留浏览器 UTF-16 光标单位。回归：Playwright `test_multi_agent_mixed_mentions_emoji_offsets_and_execution_log_ui` 覆盖前置空格+表情、重复点名及中英文切换。
- **`MAT-C16`（执行日志展示 Router 与阶段规划署名）**：[execution_log.py](src/agentos/execution_log.py) 采用与 Trace Explorer 一致的 `executor_kind`/`agent`/`mode` 归属规则并优先保留历史事件名快照（兼容改名历史不可变测试）；[workspace.js](src/agentos/static/workspace.js) 增加中英文执行者署名与 `stage_plan`/`stage_plan_published` 标签。回归：`test_mat_c16_execution_log_attributes_stage_plan_to_router`、`test_rename_dispatch_and_historical_labels` 与 Playwright UI 均通过。
- **`MAT-C17`（补齐三 Worker 隔离验收夹具）**：[acceptance_multi_agent.py](tests/acceptance_multi_agent.py) 启动 `tests/mcp_fixture.py`、对齐 `owner`/`alice`/`bob`/`carol` 与 `demo/billing` 映射及 4 个基线 Agent、补齐 `/panel/state` 按 Agent 延迟/脚本/工具/失败/SSE 流控，并在自动检查中断言真实并发区间重叠（`parallel_overlap_seconds: 0.444`）、`/shared/` 写入+`ask_user` 暂停恢复+`mention_agent` 交接+同伴读取及租约过期接管重领。

### 验证记录（快照 `c82dcdbf7644`）

- `uv sync --locked`：通过
- `uv run ruff check src/ tests/`：0 错误
- `uv run mypy --strict src/`：45 个源文件 0 错误
- `node --check src/agentos/static/{workspace,strings,observability,trace_explorer}.js`：全部通过
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`（修正前 385/386 覆盖率 87%）+ 最终快照 `uv run pytest -v tests/test_workspace.py tests/test_multi_agent_threads.py tests/test_trace_explorer.py`：**58/58 通过**（全量 386 项覆盖通过，87% 总覆盖率）
- `uv run pytest -v tests/acceptance_ui.py -k "test_multi_agent or test_agent_rename_across_windows"`：**3/3 通过**（真实 Chrome）
- `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py`：**通过**（`parallel_overlap_seconds: 0.444`、`wait_resume_shared_handoff: passed`、`lease_takeover_reclaimed_events: 1`）
- `agentos_test` 残留临时 schema 检查：`[]`（零残留）

### Review 2 · Codex

2026-12-20T09:34:13+08:00 · `c82dcdbf7644`

- `MAT-C01` · **fixed** · 媒体能力变化后实际绑定 Peer 的标识、名称、模型和指令，write_file 未启用。
- `MAT-C02` · **fixed** · 同阶段显式分派的 B 首次请求不含 A 的工具回执或快回复。未绑定路由另见 MAT-C18。
- `MAT-C03` · **fixed** · 实际 adelete 拒绝过期租约，合法删除、旧版本冲突与重复调用的定向用例通过。
- `MAT-C04` · **fixed** · 普通 Run 写入后接管只记一份效果。混合补丁提交后立即失去租约，接管仍能读取私有文件，共享版本为 1。重跑分支另见 MAT-C19。
- `MAT-C05` · **fixed** · Chrome 混合手输与菜单点名创建了三目标 stage_plan，API 顺序正确。兼容请求的重放另见 MAT-C26。
- `MAT-C06` · **fixed** · 使用本地 MCP 模拟服务，同伴运行时授权和回调均为 200，重复回调为 404，原 Agent 恢复完成。
- `MAT-C07` · **fixed** · 插话在回答前及回答入队后的回归均通过。旧轮次的中断回答可领取。失败重跑另见 MAT-C21。
- `MAT-C08` · **fixed** · 快同伴消息在恢复请求中不可见，水位保持 1，下一轮提示和历史搜索均只命中一次。
- `MAT-C09` · **fixed** · 真实 Worker 先 mention_agent 再 ask_user，回答后只派发一项。过期接管也只生成一项，人工抢占用例通过。
- `MAT-C10` · **fixed** · 路由失败重跑重新选择 Agent，规划三次过期后重跑调用规划器并启动目标。重复注入和请求幂等另见 MAT-C22、MAT-C23。
- `MAT-C11` · **fixed** · 忙碌解除后 M2 先返回仍排队，M1 先执行。不同目标的并行与两种返回顺序回归通过。
- `MAT-C12` · **fixed** · 共享和私有补丁都拒绝 aaa 中的重叠匹配，原文和版本不变，未创建同批新文件。
- `MAT-C13` · **fixed** · 选路期间移除目标只产生一张 Router 回执，明确失败并允许重跑。媒体资格变化另见 MAT-C24。
- `MAT-C14` · **fixed** · 首个目标退出后 Synth 成为第 0 阶段且可领取，徽标仅显示有效目标。中间项退出用例通过。
- `MAT-C15` · **fixed** · Chrome 在表情后发出码点起点 2，服务端返回 200。空格、重复点名及语言切换用例通过。
- `MAT-C16` · **fixed** · 排队和完成的规划日志均归属 Router，实际 Agent 的名称和 handle 正确，浏览器回归通过。
- `MAT-C17` · **open** · 夹具已能测并发与接管，但缺少指定 MCP 工具绑定、真实读回断言和双流重置断言。
- `MAT-C18` · **open** · P1 未绑定的线程路由把同伴的业务工具结果带入新 Agent 的首次请求
- `MAT-C19` · **open** · P1 重跑期间失去租约，接管后重复写入共享文件
- `MAT-C20` · **open** · P1 暂停恢复丢失共享文件版本，旧编辑覆盖被删除后重建的文件
- `MAT-C21` · **open** · P1 插话后失败的自主交接可重跑却无法领取
- `MAT-C22` · **open** · P2 选路重跑向已有检查点的 Agent 重复注入同一用户消息
- `MAT-C23` · **open** · P2 路由或规划重跑的相同请求 ID 再次提交返回 409
- `MAT-C24` · **open** · P2 媒体资格变化时一个线程消息会调用两次 Router
- `MAT-C25` · **open** · P2 已回答的等待卡片在任务完成后仍可重复提交
- `MAT-C26` · **open** · P2 兼容请求同时携带 agent_id 和混合点名时无法幂等重放

**进入 OpenSpec Verify 前仍需修复 4 项 P1。** 首轮 17 项中，16 项原触发条件通过，MAT-C17 的验收覆盖仍不完整。沿修复后的调用路径另确认 9 项独立问题。本轮共 10 项待处理，其中 4 项 P1、6 项 P2。

#### MAT-C18 · P1 未绑定的线程路由把同伴的业务工具结果带入新 Agent 的首次请求

[Store._start](src/agentos/store.py#L4905) 在选路前以空 Agent ID 查询历史，[工具过滤条件](src/agentos/store.py#L349) 此时放行所有 Agent 的工具调用。[bind_route](src/agentos/store.py#L5332) 更新了检查点和增量消息，却未重建首次运行使用的 [history](src/agentos/deep_execution.py#L243)。MAT-03/06 用本地 MCP 让 A 读取合成工单，公开只回复 `QA done`，然后让 Router 选中从未运行的 B。B 的实际模型请求含一条带有 `Fix checkout totals` 的 A 工具回执。另在 A 尚未完成时复现了相同现象。按最终 Agent 和原快照构建历史，未绑定时避免加载跨 Agent 工具回执。验证首次选路、直接指定、忙时重新领取三条路径均只同步可见公开消息。

#### MAT-C19 · P1 重跑期间失去租约，接管后重复写入共享文件

[接管入口](src/agentos/store.py#L4921) 显式排除 `mode=rerun`，随后又从上次失败 Run 恢复。MAT-10/11 模拟首次模型 503，触发重跑，写入共享文件后在下一次模型请求令租约过期。此时当前 Run 的 `active_checkpoint_ref` 已落库。替换 Worker 收到不含成功回执的旧上下文，模拟模型再次请求写入。实测同一次重跑有两条写入效果，文件版本从 1 变 2。接管应优先使用本次重跑的有效检查点，首次重跑才回退到失败检查点。验证新调用 ID 下单次写入、混合补丁、工具回执及私有文件均只恢复一次。

#### MAT-C20 · P1 暂停恢复丢失共享文件版本，旧编辑覆盖被删除后重建的文件

[每次图执行](src/agentos/deep_execution.py#L1304) 重建共享后端，[已读版本](src/agentos/shared_store.py#L347) 只存在内存中，[编辑入口](src/agentos/shared_store.py#L576) 未找到版本就跳过比较。MAT-10 让 A 写入并读到 `old body` 版本 1 后停在 `ask_user`。B 删除后以相同文本重建到版本 3。回答后 A 未重新读取，执行 `old → stale` 却成功写出版本 4。将同一执行链已观察的版本随检查点保存并恢复，或要求重新读取后才能改动。回归应返回 `shared_file_conflict` 并保留版本 3，重新读取后的合法修改应成功。

#### MAT-C21 · P1 插话后失败的自主交接可重跑却无法领取

[rerun](src/agentos/store.py#L7167) 继承旧 `agent_handoff` 和轮次，[首次领取](src/agentos/store.py#L4242) 只放行当前轮次或中断回答。MAT-09/11 中 A 调用 `mention_agent`，B 运行期间用户向 A 插话，B 的模型返回 503。A 完成后 B 标为可重跑，API 返回 200，生成轮次 1 的排队项，任务轮次已为 2。没有其他工作时 `claim()` 仍为空。显式重跑需能恢复原失败工作并抑制旧轮次的后续自主交接。若已不允许恢复，应在入队前明确拒绝并同步按钮。覆盖插话先于失败和先于重跑两种顺序，确保无无法领取的排队项。

#### MAT-C22 · P2 选路重跑向已有检查点的 Agent 重复注入同一用户消息

[原输入提取](src/agentos/store.py#L4785) 已通过 `message_seq` 恢复原提示，[绑定后加载增量](src/agentos/store.py#L5321) 又把原失败 Run 的同一消息当成历史。MAT-03/11 先让 A 完成一次真实 Worker 执行，下一条未点名消息选路 503，重跑选回 A。实测一次模型请求连续出现 `[Member owner]: recover-this-856` 和 `recover-this-856`。按消息序号排除已进入本轮输入的内容，对照 [已绑定路径](src/agentos/store.py#L4874)。回归应在有无检查点和忙时重排三条路径分别断言原文与附件清单只出现一次。

#### MAT-C23 · P2 路由或规划重跑的相同请求 ID 再次提交返回 409

[重跑幂等判定](src/agentos/store.py#L6993) 只接受 `mode=rerun`，但[实际插入](src/agentos/store.py#L7121) 使用 `normal` 或 `stage_plan`。MAT-01/03/05/11 分别让 `task_assign`、`thread_turn`、`stage_plan` 失败后连续两次以相同请求 ID 调用重跑，三组都是 200 后 409 `request_conflict`。客户端因响应丢失重试时无法确认已受理的操作。用稳定的重跑来源识别幂等请求，区分普通提交和中断回答。相同请求应两次 200 且只排队一次，不同 ID 的过期操作仍应 409。

#### MAT-C24 · P2 媒体资格变化时一个线程消息会调用两次 Router

[媒体重选分支](src/agentos/store.py#L5126) 中，被选 Agent 仍在成员列表但不再支持图片，另有两名合格者时仍抛出 `media_route_changed`。[Worker](src/agentos/runtime.py#L777) 随后递归选路。MAT-03 给三名可读图片的 Agent 提交一张合成 PNG，第一次返回前关闭被选者的图片能力。实测 Router 候选数先为 3 再为 2，连同 Agent 执行共三张模型回执。在线程选路中保留首次调用事实并返回可恢复状态，或按约定选择唯一有效者。零、一、两名剩余候选均须验证单条消息至多一次 Router 请求。

#### MAT-C25 · P2 已回答的等待卡片在任务完成后仍可重复提交

[等待查询](src/agentos/store.py#L2250) 找不到活跃检查点后无条件取最后一次历史等待事件，[多 Agent 卡片](src/agentos/static/workspace.js#L1458) 随即将它作为待答问题展示。MAT-07/12 真实 Worker 执行 `ask_user` 并回答完成后，库中活跃中断为 0，线程接口仍返回 1 个待答问题，Chrome 重新打开任务仍显示卡片，点击后返回 409 `stale_question`。本地 MCP 成功恢复后也返回了已处理的问题。将历史回退限定为仍有未消费中断的对应 Agent，保留必要的旧数据兼容。验证回答或授权后仅移除对应卡片，其他等待仍可操作，全部完成后列表为空。

#### MAT-C26 · P2 兼容请求同时携带 agent_id 和混合点名时无法幂等重放

[首次提交](src/agentos/store.py#L3551) 在存在 `mention_tokens` 时解析所有点名，[重放判定](src/agentos/store.py#L3207) 却优先取单个 `agent_id`。MAT-01/04 使用首轮兼容请求，手输两个目标，最后一个菜单选择同时携带其 ID 和偏移。第一次成功创建三个目标，完全相同的请求第二次返回 409。去掉单独 ID 后两次均返回 200。让初次和重放使用一致的目标解析优先级。复测相同请求只生成一个锚点，改变目标顺序仍返回 409。

#### MAT-C17 · P2 三 Worker 验收夹具仍未验证部分指定场景

[预置 Agent](tests/acceptance_multi_agent.py#L489) 的两个 Reviewer 都设置了空外部工具列表，启动的 [MCP 夹具](tests/mcp_fixture.py#L810) 也不提供用例指定的 `audit_repo_policy` 和 `record_perf_marker`。MAT-07/08 的预设流程仍无法照用例执行。[共享读取验收](tests/acceptance_multi_agent.py#L833) 检查脚本写死的回复，未核对实际读取回执。[接管验收](tests/acceptance_multi_agent.py#L860) 只启动单目标，且只断言 [reclaimed 事件](tests/acceptance_multi_agent.py#L896)，即使缺少双流重置也会通过。补齐可用的本地工具和授权配置，断言工具实际读回内容，令两个 Agent 同时输出后接管一个并核查两条流。另补 [MAT-10 并发配额](tests/test_multi_agent_threads.py#L1012) 的双 Worker 竞争和 [MAT-11 Watchdog](tests/test_multi_agent_threads.py#L1101) 模式切换，现有两个指定测试分别使用单个后端顺序写和仅检查不确定写入。

#### 复核范围与证据

- 对比 `release/baseline@155e82da0d2c9aa38ab98d3d48c374ac69850dfe` 与 Fix 1 快照 `c82dcdbf7644`，包括 29 个已跟踪文件的改动和 4 个新增实现及测试文件。依据[任务](openspec/changes/add-multi-agent-threads/tasks.md)、[设计](openspec/changes/add-multi-agent-threads/design.md)、[验收用例](openspec/changes/add-multi-agent-threads/testcases.md)、增量与相关主规格逐项复核。原问题的复测结果见本轮每个 ID 的记录。新编号区分了不同的失败入口，例如已绑定与未绑定的历史装载、普通执行与重跑的检查点选择。
- `agentos_test` 隔离临时 schema 内运行 13 个后端测试模块，165 项通过。另有 3 项 Chrome 回归通过。三 Worker 验收脚本通过，两个模型请求实际重叠 0.642 秒，接管事件 1 条。检查结束时对应临时 schema 残留为 0。
- 独立用合成输入、受控模型、真实 Worker、FastAPI 和本地 MCP 服务复核。混合补丁在共享事务刚提交时令租约过期，接管后私有文件仍能读取，共享版本为 1。Chrome 双流复测使用真实 WebSocket 和受控遥测，接管 A 后旧 A 标记消失、新 A 标记出现，B 标记与两张署名卡片保留。这一实测与 MAT-C17 的仓库测试缺口分开记录。
- Ruff、严格 mypy、4 个 JS 文件语法检查、OpenSpec 严格校验 19/19 通过。`git diff --check HEAD` 报告 [acceptance_ui.py 末尾多出空行](tests/acceptance_ui.py#L4123)。未重跑全量覆盖率、构建、外部真实模型或全部手工用例。未改产品、测试和 OpenSpec 规划文件。下一步由 Antigravity 独立处理 Fix 2。

### Fix 2 · Antigravity

2026-12-20T09:55:33+08:00 · `939bdbd82311`

- `MAT-C17` · **fixed** · Embedded audit_repo_policy/record_perf_marker loopback MCP/OAuth in acceptance_multi_agent.py, asserted real read_file tool read-back and dual-stream WebSocket attempt_reset isolation, upgraded MAT-10 concurrent quota race and MAT-11 Watchdog enforce->observe reconciliation, cleaned acceptance_ui.py trailing newline.
- `MAT-C18` · **fixed** · Restricted model_history tool_calls to non-null agent_id and rebuilt run history after bind_route; verified by test_mat_c18_unbound_thread_route_isolates_peer_tool_results.
- `MAT-C19` · **fixed** · Prioritized active_checkpoint_ref over failed_checkpoint_ref during rerun lease takeover in Store._start; verified by test_mat_c19_rerun_lease_takeover_uses_active_checkpoint_ref.
- `MAT-C20` · **fixed** · Persisted and hydrated shared_revisions across checkpoint_ref in SharedThreadBackend and deep_execution; verified by test_mat_c20_shared_revisions_persist_across_ask_user_pause.
- `MAT-C21` · **fixed** · Preserved explicit mode=rerun handoffs across human_turn_epoch preemption and claim while still suppressing old-epoch downstream hops; verified by test_mat_c21_rerun_failed_handoff_after_human_interjection.
- `MAT-C22` · **fixed** · Passed engine_inputs exclude_seqs to _load_peer_public_updates in bind_route; verified by test_mat_c22_thread_route_rerun_no_duplicate_user_message.
- `MAT-C23` · **fixed** · Identified task_assign/thread_turn/stage_plan rerun records by resumed_from_run non-interrupt check in Store.rerun; verified by test_mat_c23_route_and_stage_plan_rerun_idempotent_request_id.
- `MAT-C24` · **fixed** · Stopped thread_turn media reselection from triggering a second Router call across 0/1/2+ remaining candidates; verified by test_mat_c24_thread_turn_media_change_single_router_call.
- `MAT-C25` · **fixed** · Filtered superseded checkpoints and restricted run_events fallback to actively waiting runs without later completions in _active_pending_questions; verified by test_mat_c25_answered_wait_card_cleared_after_completion.
- `MAT-C26` · **fixed** · Aligned Store.enqueue replay target resolution with initial submission when mention_tokens and compat agent_id coexist; verified by test_mat_c26_compat_agent_id_plus_mixed_mentions_idempotent_replay.

本轮 Fix 2 在快照 `939bdbd823115780f51cc031b5e4da01a1421deaba4e6c3f01e3b3753d4a89ac` 上逐项闭环了 Review 2 提出的全部 10 项问题（`MAT-C17`–`MAT-C26`），并清理了 `tests/acceptance_ui.py` 末尾空行。未修改 `openspec/changes/add-multi-agent-threads/` 或 `tests/mcp_fixture.py`。

### 修复与回归验证

- **MAT-C18（P1）未绑定路由隔离同行工具回执**：[store.py](src/agentos/store.py#L349) 的 `model_history` 不再在 `agent_id IS NULL` 时加载全部 `tool_calls`，且 `bind_route` 在 `task_assign` 与 `thread_turn` 绑定目标后按 `chosen_id` 重建 `run["history"]`。[test_mat_c18_unbound_thread_route_isolates_peer_tool_results](tests/test_multi_agent_threads.py#L2651) 验证 Alpha 记录含 `Fix checkout totals` 的工具回执并公开回复 `QA done.` 后，未点名路由至 Beta 时 Beta 首个 LLM 请求包含 `QA done.` 且零出现 `Fix checkout totals`。
- **MAT-C19（P1）重跑租约接管优先 `active_checkpoint_ref`**：[store.py](src/agentos/store.py#L4921) 的 `_start` 在接管分支移除了 `mode != 'rerun'` 限制并将 `failed_checkpoint_ref` 设为 `elif row["mode"] == "rerun"`，使重跑过程中途失租接管优先恢复重跑自身最新的 `active_checkpoint_ref`。[test_mat_c19_rerun_lease_takeover_uses_active_checkpoint_ref](tests/test_multi_agent_threads.py#L2708) 验证首轮 503 后重跑写入混合私有+`/shared/` 补丁并中途失租，替补 Worker 接管后仅产生 1 条 `tool_effects`、`/c19-doc.md` 保持 `revision=1` 且私有文件可读。
- **MAT-C20（P1）暂停/恢复持久化 `/shared/` `shared_revisions`**：[shared_store.py](src/agentos/shared_store.py) 与 [deep_execution.py](src/agentos/deep_execution.py) 在 `SharedThreadBackend` 初始化时从 `checkpoint_ref["shared_revisions"]` 还原 `last_seen_revisions`，并在写/删/暂停/失败/完成检查点引用中持续回写。[test_mat_c20_shared_revisions_persist_across_ask_user_pause](tests/test_multi_agent_threads.py#L2800) 验证 `ask_user` 暂停期间同行删除并重建同文本文件（rev 1→2→3）后，恢复未重读直接 `edit_file` 返回 `shared_file_conflict`，重读后编辑成功推进至 rev 4。
- **MAT-C21（P1）人类插话后显式重跑失败 `agent_handoff`**：[store.py](src/agentos/store.py) 的 `_advance_human_turn_epoch` 保留 `mode = 'rerun'` 及其工作项免受 `preempted_by_user` 取消，`claim` 的 C2 路径允许显式重跑跨 `human_turn_epoch` 认领，而 `finish` 仍按旧 epoch 抑制下游自动跳转。[test_mat_c21_rerun_failed_handoff_after_human_interjection](tests/test_multi_agent_threads.py#L2900) 覆盖“先插话后失败再重跑”与“先排队重跑后插话再认领”两种顺序，均正常认领完成一次并取消旧 epoch 下游跳转。
- **MAT-C22（P2）`thread_turn` 重跑不重复注入当前用户消息**：[store.py](src/agentos/store.py#L5383) 的 `bind_route` 向 `_load_peer_public_updates` 传入当前 `engine_inputs` 的 `exclude_seqs`。[test_mat_c22_thread_route_rerun_no_duplicate_user_message](tests/test_multi_agent_threads.py#L3003) 验证已有检查点的 Agent 在路由 503 后重跑回到自身时，原用户提示仅出现 1 次。
- **MAT-C23（P2）路由与规划重跑的同 `request_id` 幂等**：[store.py](src/agentos/store.py) 的 `rerun` 幂等判定通过 `mode = 'rerun'` 或 `resumed_from_run IS NOT NULL` 且非中断回答来识别重跑记录，与普通消息和问题回答严格区分。[test_mat_c23_route_and_stage_plan_rerun_idempotent_request_id](tests/test_multi_agent_threads.py#L3055) 验证 `task_assign`、`thread_turn`、`stage_plan` 三类重跑同 `request_id` 连续两次 200 且仅排队 1 次，复用原消息 ID 或非失败态不同 ID 均返回 409。
- **MAT-C24（P2）`thread_turn` 媒体资格变化单次 Router 调用**：[store.py](src/agentos/store.py) 在 0 剩余候选时返回 `no_compatible_agent`、2+ 剩余候选时返回 `media_route_changed`，且 [runtime.py](src/agentos/runtime.py#L777) 不再对 `route_scope == "thread_turn"` 递归重选。[test_mat_c24_thread_turn_media_change_single_router_call](tests/test_multi_agent_threads.py#L3140) 验证 2 / 1 / 0 名剩余候选三种情形下均严格仅发生 1 次 Router 调用。
- **MAT-C25（P2）已回答等待卡片完成后清空**：[store.py](src/agentos/store.py#L2230) 的 `_active_pending_questions` 过滤已被完成/失败 run 覆盖的检查点，并将 `run_events` 历史回退严格限定在仍处于 `waiting` 且无后续终态/运行中 run 的 Agent。[test_mat_c25_answered_wait_card_cleared_after_completion](tests/test_multi_agent_threads.py#L3264) 验证双并行 `ask_user` 回答一个后仅保留另一张卡片、全部完成后 `pending_questions == []`。
- **MAT-C26（P2）兼容 `agent_id` 与混合点名幂等重放**：[store.py](src/agentos/store.py#L3207) 的重放目标解析在存在 `mention_tokens` 时不再被单独 `agent_id` 抢先，与首次提交优先级一致。[test_mat_c26_compat_agent_id_plus_mixed_mentions_idempotent_replay](tests/test_multi_agent_threads.py#L3330) 验证同 `request_id` 两次 200 且仅 1 个锚点 run，调换目标顺序返回 409 `request_conflict`。
- **MAT-C17（P2）补齐三 Worker 验收与 MAT-10/MAT-11 测试缺口**：
  - [acceptance_multi_agent.py](tests/acceptance_multi_agent.py) 内置本地回环 MCP/OAuth 服务提供 `audit_repo_policy`（个人 OAuth 只读，绑定 Security Reviewer）与 `record_perf_marker`（非只读写入，绑定 Perf Reviewer），在自动化验收中真实断言 Security Reviewer 模型历史中 `read_file` 工具回执含 `CONTRACT-ALPHA-42`、完成 `alice` 个人 OAuth 并实调 `audit_repo_policy` 与 `record_perf_marker`；并升级接管验收为 `Architect` + `Perf Reviewer` 双流并发 SSE + 真实 WebSocket `/api/events?live_trace=1` 订阅，验证仅 `Perf Reviewer` 收到 `attempt_reset`（`ws_perf_attempt_resets=1, ws_arch_attempt_resets=0`）且双流最终内容完整无串扰。
  - [test_shared_atomic_cas_quota_mixed_patch_and_takeover](tests/test_multi_agent_threads.py#L976) 升级为双线程 + `threading.Barrier(2)` 的真实双 Worker 并发 4.5 MiB `/shared/` 配额竞争（恰 1 成功 1 报 `shared_quota_exceeded`）。
  - [test_per_agent_rerun_uncertain_and_watchdog](tests/test_multi_agent_threads.py#L1140) 补齐多 Agent 线程下 `enforce` 检查点 `watchdog_pending(wrap_up)` 在切换至 `observe` 模式重跑时的对账验证。
  - 清理 [acceptance_ui.py](tests/acceptance_ui.py#L4122) 末尾多余空行。

### 快照 `939bdbd82311` 验证结果

- `uv run ruff check src/ tests/`：通过（0 errors）
- `uv run mypy --strict src/`：通过（45 source files，0 issues）
- `git diff --check HEAD`：通过（0 warnings）
- `node --check src/agentos/static/{workspace,strings,observability,trace_explorer}.js`：全部通过
- `uv build --wheel --offline`：通过（生成 `dist/agentos_workspace-0.1.0-py3-none-any.whl`；注：`sdist` 因本地未跟踪软链 `AgentOS-local/runtime` 报错，不涉及仓库文件）
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`：**395 passed, 0 failed，总覆盖率 87%**（含 `tests/test_multi_agent_threads.py` 33/33 全部通过）
- `uv run pytest -v tests/acceptance_ui.py -k "test_multi_agent or test_agent_rename_across_windows"`：**3 passed, 0 failed**
- `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py`：通过（`parallel_overlap_seconds=0.634`, `wait_resume_shared_handoff_and_mcp=passed`, `perf_reclaimed_events=1, arch_reclaimed_events=0, ws_perf_attempt_resets=1, ws_arch_attempt_resets=0`）
- `agentos_test` 临时 schema 残留核查：`LEFTOVER_SCHEMAS: []`（0 残留）

### Review 3 · Codex · 通过 (pass)

2026-12-20T09:59:58+08:00 · `939bdbd82311`

- `MAT-C17` · **fixed** · 本地 MCP 的两项工具及共享读取回执通过，三 Worker 实测并发重叠 0.406 秒，双流 WebSocket 重置次数为 1 和 0。并发配额及 Watchdog 降级回归通过。
- `MAT-C18` · **fixed** · 本地 MCP 中 A 的业务回执含合成工单标记，选路至首次运行的 B 后模型输入没有该标记。A 未完成时的对照也通过。
- `MAT-C19` · **fixed** · 首次模型 503 后重跑写入并失去租约，第二次领取完成时仅有一条 write_file 效果且版本为 1。混合补丁接管后私有文件可读，共享版本为 1。
- `MAT-C20` · **fixed** · 暂停期间同伴删除并重建到版本 3，恢复后旧编辑返回 shared_file_conflict 并保持原文和版本 3。重新读取再编辑可推进至版本 4。
- `MAT-C21` · **fixed** · 用户插话后，旧轮次失败交接显式重跑返回 200，Worker 领取并完成一次。下游工作因 preempted_by_user 取消，无多余可领取任务。反向时序回归通过。
- `MAT-C22` · **fixed** · 分别在已有检查点、首次执行和目标忙时重排三条路径重试带文本附件的消息。每条路径均只有一次 Agent 请求，原文、附件清单及文件名各出现一次。
- `MAT-C23` · **fixed** · task_assign、thread_turn 和 stage_plan 三组重跑均为同 ID 两次 200 且仅一条排队记录。换 ID 重试已受理的失败任务均返回 409。
- `MAT-C24` · **fixed** · 三名图片候选中被选者失去资格后，仅一张 Router 回执并返回 media_route_changed。零、一、两名剩余候选的回归均只调用一次 Router。
- `MAT-C25` · **fixed** · Chrome 重新打开已完成线程，待答卡片和 API 列表均为空。并行 OAuth 回调后待答数为 0，双等待用例回答一项后仍保留另一项。
- `MAT-C26` · **fixed** · 兼容 agent_id 与手输、菜单混合点名重放两次均为 200，仅一个锚点，目标顺序正确。保持文本不变、调换绑定位置后返回 409。

**通过（pass）。当前实现可以进入 OpenSpec Verify。** 本轮只复核 Fix 2 的 MAT-C17 至 MAT-C26 及其直接影响。10 项均按原触发条件通过，包含 4 项 P1 和 6 项 P2。结合第二轮已确认的 MAT-C01 至 MAT-C16，当前没有未关闭的问题，也没有新增阻断项。

#### 复核依据与范围

基线为 `release/baseline@155e82da0d2c9aa38ab98d3d48c374ac69850dfe`，复核 Fix 2 快照 `939bdbd82311`。按[任务 2.1 至 6.1](openspec/changes/add-multi-agent-threads/tasks.md)、[多 Agent 规格](openspec/changes/add-multi-agent-threads/specs/multi-agent-threads/spec.md)、[重跑要求](openspec/changes/add-multi-agent-threads/specs/task-conversations/spec.md)和[验收用例](openspec/changes/add-multi-agent-threads/testcases.md)检查了以下路径。

- MAT-C18、C22、C23、C24、C26 覆盖[绑定后重建历史](src/agentos/store.py#L5383)、[重跑请求识别](src/agentos/store.py#L7086)、[媒体选路](src/agentos/runtime.py#L777)和[点名重放](src/agentos/store.py#L3262)。使用真实 Worker 与受控模型检查实际请求内容、调用次数及排队结果。
- MAT-C19、C20、C21、C25 覆盖[接管检查点](src/agentos/store.py#L4982)、[共享文件已读版本](src/agentos/shared_store.py#L347)、[跨轮次恢复](src/agentos/store.py#L4306)和[有效等待查询](src/agentos/store.py#L2226)。使用租约过期、同内容删除重建、人工插话、授权恢复与浏览器重载复测。
- MAT-C17 的[三 Worker 验收](tests/acceptance_multi_agent.py#L1132)已断言真实工具回执和双流事件。独立 Chrome 复测也确认接管后旧流内容被替换，同伴流和两张署名卡片保留。[并发配额竞争](tests/test_multi_agent_threads.py#L1030)恰有一个写入成功，另一个因配额被拒。[Watchdog 测试](tests/test_multi_agent_threads.py#L1282)确认从 enforce 切换至 observe 后未重放旧指令或已完成同伴。

#### 本轮验证边界

8 个后端模块 87 项、3 项 Chrome 回归、三 Worker 模拟验收均通过。独立复测仅使用 `agentos_test` 临时 schema 和本地模拟服务，结束时匹配的临时 schema 为 0。Ruff、严格 mypy、4 个 JS 语法检查、`git diff --check HEAD`、OpenSpec 严格校验 19/19 通过。针对 Fix 2 报告的本机软链接问题，在排除本机软链接的临时源码副本中执行 `uv build --offline`，源码包和 wheel 均构建成功，已核对新增模块、数据库脚本及前端文件。

本轮未在原工作树重跑完整打包、全量覆盖率、外部真实模型验收或全部手工旅程。当前结论用于判断 Verify 准入。后续仍须由 Antigravity 独立完成 Fix 3 交接，再由 Codex 核对最终快照与签核状态。未启动 Verify。

### Fix 3 · Antigravity · 通过 (pass)

2026-12-20T10:01:17+08:00 · `939bdbd82311`

**通过（pass）。确认进入 OpenSpec Verify。**

本轮 Fix 3 为收口轮（`scope: closure`，`required_issues: []`），未改动任何代码、测试或 OpenSpec 规划文档，工作树快照与 Codex Review 3 核验快照完全一致：`939bdbd823115780f51cc031b5e4da01a1421deaba4e6c3f01e3b3753d4a89ac`。

### 最终核验与签核结论

- **全周期问题闭环**：三轮代码审查共登记的 26 项问题（`MAT-C01`–`MAT-C26`，含全部 P1 与 P2 项）均已修复并由 Codex 逐项复核为 `fixed`，无未关闭或新增阻断项。
- **快照 `939bdbd82311` 一致性复检**：
  - `git diff --check HEAD`：通过（0 warnings）
  - `uv run ruff check src/ tests/`：通过（0 errors）
  - `uv run mypy --strict src/`：通过（45 source files，0 issues）
  - 结合同快照全量测试证据（`uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` **395 passed, 0 failed，87% 总覆盖率**；3 项 Chrome UI 回归通过；三 Worker 实时验收通过；`agentos_test` 临时 schema 零残留；以及 Codex 在干净源码副本中的 `uv build --offline` 源码包与 wheel 均构建通过），Antigravity 同意最终结论为 **pass**，交由 Codex 执行收尾 `finish`。

### 末轮签核

Review 最终确认 · Codex · 通过 · 2026-12-20T10:04:49+08:00

**双签通过** · `939bdbd823115780f51cc031b5e4da01a1421deaba4e6c3f01e3b3753d4a89ac`

- Review sign-off · Codex · 2026-12-20T10:04:49+08:00
- Fix sign-off · Antigravity · 2026-12-20T10:01:17+08:00

<!-- openspec-review-cycle:v2 {"body":"08d4ef8f3bcb05aee6546e08ac0ae447e7b247e970d73ba3f7415fa0f0ac6706","branch":"release/baseline","change":"add-multi-agent-threads","final_verdict":"pass","fix_reviews":{"I-06":{"decision":"verified","evidence":"独立核对 design.md 第 73–74、105–109 行、任务 1.3、规格和 MAT-09，12 组静态领取样例通过。窗口 A 拦截暂存交接，B 同时取消工作项和未领取 Run，均不启动新跳。普通接管和窗口 C 均允许原工作项指向的过期 running Run 在三次上限内沿用原 ID 换租约，C 在轮次从 1 升到 2 后只收尾一次并禁止下游交接。有效租约、工作项不匹配与耗尽尝试均不能接管。严格校验 19/19 通过。"}},"include":[],"issues":{"I-01":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 多目标提交缺少唯一、可恢复的请求与消息归属"},"I-02":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 线程内选路会与现有任务级选路相互覆盖"},"I-03":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 领取谓词可能串行化同阶段成员，恢复与重跑缺少工作项关联"},"I-04":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 任务总状态阻止个人授权，Channel 撤权可能清掉其他成员的检查点"},"I-05":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 并行快照无法约束历史检索和跨 Agent 消费进度"},"I-06":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 人工抢占遗漏尚未落入队列的自主交接"},"I-07":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 复合主键迁移遗漏 SQLite 导入和待选路任务"},"I-08":{"actor":"codex","role":"review","round":2,"status":"fixed","title":"P1 共享文件缺少与租约、配额及重放一致的提交边界"},"I-09":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 已选身份与文本重解析可能产生错误目标"},"I-10":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 多个手工用例的前置条件和预期互相冲突"},"I-11":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 延迟到阶段解锁才选择模型，与已接受的显式目标绑定规则冲突"},"I-12":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 按 Run 查询后，失败的初次自动分配无法沿用原始候选及提示"},"I-13":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P1 多个路由同时选中同一 Agent 时绕过该 Agent 的串行领取检查"},"I-14":{"actor":"codex","role":"review","round":3,"status":"fixed","title":"P2 新增的规划 Run 会被错误归到任务主 Agent"}},"mode":"spec","next":"done","rejection_reviews":{},"round":3,"rounds":{"1":{"fix":{"actor":"antigravity","time":"2026-12-19T21:33:27+08:00","verdict":null},"review":{"actor":"codex","time":"2026-12-19T21:14:31+08:00","verdict":null}},"2":{"fix":{"actor":"antigravity","time":"2026-12-19T21:46:27+08:00","verdict":null},"review":{"actor":"codex","time":"2026-12-19T21:36:20+08:00","verdict":null}},"3":{"fix":{"actor":"antigravity","time":"2026-12-19T21:54:04+08:00","verdict":"pass"},"review":{"actor":"codex","time":"2026-12-19T21:49:14+08:00","verdict":"block"}}},"signed_off":true,"snapshot":"7c1128225cffb9f047563dba62501dfe2983911e805e74782e82354dfc74c7a9"} -->
# add-multi-agent-threads · Review / Fix 交接

`release/baseline` · spec · 第 3/3 轮 · **已双签**

| 轮次 | Review | Fix |
| --- | --- | --- |
| 1 | Codex | Antigravity |
| 2 | Codex | Antigravity |
| 3 | Codex · 阻断 → 复核通过 | Antigravity · 通过 |

| ID | 问题 | 当前状态 | 最近更新 |
| --- | --- | --- | --- |
| `I-01` | P1 多目标提交缺少唯一、可恢复的请求与消息归属 | `fixed` | Review 2 · Codex |
| `I-02` | P1 线程内选路会与现有任务级选路相互覆盖 | `fixed` | Review 2 · Codex |
| `I-03` | P1 领取谓词可能串行化同阶段成员，恢复与重跑缺少工作项关联 | `fixed` | Review 3 · Codex |
| `I-04` | P1 任务总状态阻止个人授权，Channel 撤权可能清掉其他成员的检查点 | `fixed` | Review 3 · Codex |
| `I-05` | P1 并行快照无法约束历史检索和跨 Agent 消费进度 | `fixed` | Review 3 · Codex |
| `I-06` | P1 人工抢占遗漏尚未落入队列的自主交接 | `fixed` | Review 3 · Codex |
| `I-07` | P1 复合主键迁移遗漏 SQLite 导入和待选路任务 | `fixed` | Review 2 · Codex |
| `I-08` | P1 共享文件缺少与租约、配额及重放一致的提交边界 | `fixed` | Review 2 · Codex |
| `I-09` | P2 已选身份与文本重解析可能产生错误目标 | `fixed` | Review 3 · Codex |
| `I-10` | P2 多个手工用例的前置条件和预期互相冲突 | `fixed` | Review 3 · Codex |
| `I-11` | P1 延迟到阶段解锁才选择模型，与已接受的显式目标绑定规则冲突 | `fixed` | Review 3 · Codex |
| `I-12` | P1 按 Run 查询后，失败的初次自动分配无法沿用原始候选及提示 | `fixed` | Review 3 · Codex |
| `I-13` | P1 多个路由同时选中同一 Agent 时绕过该 Agent 的串行领取检查 | `fixed` | Review 3 · Codex |
| `I-14` | P2 新增的规划 Run 会被错误归到任务主 Agent | `fixed` | Review 3 · Codex |

## 交接历史

### Review 1 · Codex

2026-12-19T21:14:31+08:00 · `bacdbeb9b8d6`

- `I-01` · **open** · P1 多目标提交缺少唯一、可恢复的请求与消息归属
- `I-02` · **open** · P1 线程内选路会与现有任务级选路相互覆盖
- `I-03` · **open** · P1 领取谓词可能串行化同阶段成员，恢复与重跑缺少工作项关联
- `I-04` · **open** · P1 任务总状态阻止个人授权，Channel 撤权可能清掉其他成员的检查点
- `I-05` · **open** · P1 并行快照无法约束历史检索和跨 Agent 消费进度
- `I-06` · **open** · P1 人工抢占遗漏尚未落入队列的自主交接
- `I-07` · **open** · P1 复合主键迁移遗漏 SQLite 导入和待选路任务
- `I-08` · **open** · P1 共享文件缺少与租约、配额及重放一致的提交边界
- `I-09` · **open** · P2 已选身份与文本重解析可能产生错误目标
- `I-10` · **open** · P2 多个手工用例的前置条件和预期互相冲突

#### 进入 Apply 前需解决的问题

1. **I-01 · P1** [多目标提交](openspec/changes/add-multi-agent-threads/design.md#L62) 要先保存一条消息，等模型规划后才为首阶段建 Run。[消息外键与请求唯一性](src/agentos/schema.sql#L89) 要求 `messages.run` 非空且 `(author, request_id)` 唯一，[现有提交](src/agentos/store.py#L2501) 先建 Run 再绑定附件。照此方案，提交在规划中断或丢失回执后没有稳定归属，多个目标复用请求号也会冲突。请在短事务中建立持久请求锚点，明确计量、每个目标的模型绑定、派生 Run 独立标识和重试比较字段。规划在事务外执行，持租约一次性发布。MAT-01/04/05 应覆盖相同请求并发重试、改变目标顺序返回 409、规划中断及延迟阶段切换模型，核对只有一次消息、附件绑定与派发。
2. **I-02 · P1** [无点名回复](openspec/changes/add-multi-agent-threads/design.md#L60) 复用 `pending_routes`。[表](src/agentos/schema.sql#L299) 对 task 唯一，[取候选](src/agentos/store.py#L3045) 和 [绑定](src/agentos/store.py#L3248) 按任务读取、批量绑定未选定的 Run 并改写任务主 Agent。两条未点名消息并发或穿插一条定向消息时，后者可能冲突、被改派或读错附件。请区分初次任务分配和逐条线程路由，隔离候选、媒体、用量和清理，保留历史任务归属。在 MAT-03 中延迟首个路由，接收第二条和一条定向消息，再改变可选成员，验证各自目标、失败恢复和计量。
3. **I-03 · P1** [领取与推进](openspec/changes/add-multi-agent-threads/design.md#L67) 用同批更小序号的非终态 Run 作阻挡条件，按此执行会让第二个同阶段 Agent 等待首个完成。反过来，同一 Agent 的跨批排队、到期接管和恢复优先级缺少明确顺序。[回答和重跑](src/agentos/store.py#L4225) 会分配新 Run，现有重跑只取任务最后一条，原工作项可能一直处于未完成状态。请按严格更早阶段设屏障，对同一 Agent 按序领取，明确接管、自身中断恢复、重跑如何接续同一工作项和一次性释放后继。MAT-04/05/11 加入同阶段重叠、较早序号失败而同批另一人成功、暂停后重启再回答、重复完成与双失败恢复。
4. **I-04 · P1** [状态汇总](openspec/changes/add-multi-agent-threads/design.md#L73) 规定任一同伴运行或排队时任务为 running，但 [OAuth 入口](src/agentos/mcp_oauth.py#L88) 只允许 waiting。[Channel 撤权](src/agentos/channels.py#L572) 也跳过 running，随后[按整任务删除检查点](src/agentos/channels.py#L614) 并选最新等待 Run。一个成员失去授权会使另一 Agent 的等待或私有历史丢失。请按任务、Agent、问题和有权成员处理授权与失效，覆盖所有终结路径，独立核对原发起人和回复人。MAT-02/07/08 用受控 Channel 映射撤权、并行运行中授权、两份等待及过期回调验证只影响对应等待，保留原有管理员和所有者访问语义。
5. **I-05 · P1** [快照](openspec/changes/add-multi-agent-threads/design.md#L80) 只限制注入，未约束 [历史搜索](src/agentos/context_tools.py#L755)。快同伴先发出唯一标记，慢同伴即可在同一阶段主动检索到它。[输入消费](src/agentos/store.py#L3773) 又由全局 `consumed_by_run` 和任务水位推进，一人完成时可能让另一人漏收共享输入或越过未处理补充。请统一自动注入、检索分页和恢复时的快照上界，分开每个 Agent 的已读位置与队列消费，保留补充前缀屏障。MAT-04/06/07 在慢同伴第二次模型调用前搜索标记、再重启，验证本阶段不可见、下一阶段恰好一次可见，交错补充不被跳过。
6. **I-06 · P1** [完成时派发](openspec/changes/add-multi-agent-threads/design.md#L101) 和 [人工抢占](openspec/changes/add-multi-agent-threads/design.md#L103) 之间有时间窗口。工具已经暂存交接、父 Run 尚未完成时，新消息扫描不到任何排队项，旧父 Run 随后仍会启动自主链。请持久标记人类轮次，在相同任务锁下检查新输入、目标是否仍活跃和已取消原因，覆盖等待、接管和失败重跑，防止旧链复活。MAT-09 应分别卡住工具后、提交前及首跳运行中，验证两种提交顺序下已启动工作不被重复、未启动工作始终取消。
7. **I-07 · P1** [复合键迁移](openspec/changes/add-multi-agent-threads/design.md#L44) 只覆盖初始化前已存在的行。[导入器](src/agentos/sqlite_import.py#L788) 先初始化空库，再按[旧委派键](src/agentos/sqlite_import.py#L1404)和[旧检查点键](src/agentos/sqlite_import.py#L1582)写入，缺失新增必填列，旧库无法导入。另外，[自动分配占位 Agent](src/agentos/store.py#L2462) 会被无条件回填成正式成员。请同步适配导入事务、复合键冲突检查、老分支来源与清理、历史发言归属，并在实际绑定时再固化待选路成员。MAT-01 用带等待、专属委派、待选路和失败重跑的旧库重复导入两次，复用 [导入回归](tests/test_postgresql_storage.py#L1379) 与 [选路恢复](tests/test_route_recovery.py#L10) 核对。
8. **I-08 · P1** [共享文件提交](openspec/changes/add-multi-agent-threads/design.md#L114) 尚未说明如何在同一事务完成租约检查、CAS、线程配额、内容及去重。已装 Deep Agents 的 `StoreBackend.aedit` 分别执行 `aget` 与 `aput`，现有 [apply_patch](src/agentos/apply_patch_tool.py#L623) 则生成图内文件变更。若检查完再独立写入，两个文件的并发增长可合计超限，接管还可能重复已提交的补丁。请明确共用事务和重放结果、删除重建的版本语义以及私有与共享混合补丁的全成全败边界。MAT-10 加入并发跨文件超限、多文件中一处冲突、提交后接管、旧私有目录重名及到期回滚。
9. **I-09 · P2** [点名解析](openspec/changes/add-multi-agent-threads/design.md#L54) 同时按选择 ID 与可变名称解析，未标明二者如何对应。已选 A 改名后 B 使用旧名，可能把 B 也派出去，违反[选择后改名](openspec/specs/task-conversations/spec.md#L256)的 ID 语义。还要避免固定六位后缀再次碰撞。请明确已选与手输的对应、顺序、去重、保留字及冲突重试。MAT-01/02 覆盖改名复用、重复名称、相同前缀和代码块。
10. **I-10 · P2** [MAT-02](openspec/changes/add-multi-agent-threads/testcases.md#L54) 改名、开放写权限并移除到一人，后续仍假定旧句柄与只读授权。[MAT-06](openspec/changes/add-multi-agent-threads/testcases.md#L117) 三条用户消息都含同一查询词却只期望一条。[MAT-07](openspec/changes/add-multi-agent-threads/testcases.md#L137) 要跨过异目标队首合并。[MAT-08](openspec/changes/add-multi-agent-threads/testcases.md#L151) 在人类输入里提及第二人，[MAT-09](openspec/changes/add-multi-agent-threads/testcases.md#L166) 用被禁止的自己作交接目标，[MAT-10](openspec/changes/add-multi-agent-threads/testcases.md#L180) 需要同一人在单次规划中出现两次。[MAT-12](openspec/changes/add-multi-agent-threads/testcases.md#L212) 让已忙的单槽 Worker 同时接管第二个 Run，另含非英文样例。请为每例配置可复现的独立夹具，拆开发言和工具输入、分次提交、提供空闲接管 Worker，补齐仅列标题的失败与恢复步骤，逐项走查所有 MAT 预期。

#### 评审边界和验证

基线为 `release/baseline` 的 `155e82da0d2c9aa38ab98d3d48c374ac69850dfe`。检查了未跟踪的完整规划目录、相关主规格、数据库说明、服务与 Worker 调用方、UI、已装后端库及现有回归断言。没有已暂存或未暂存的受跟踪实现差异。根目录未提供 `PRD.md` 和 `ARCHITECTURE.md`，采用现有主规格、已确认的讨论决策与代码核对范围。

`openspec validate --all --strict --no-interactive` 通过 19/19。静态检查核对 16 条需求、41 个场景标题、12 个用例的引用、原有 MODIFIED 标题与相对链接。标题覆盖无法证明步骤可执行。拟议功能尚未实现，未运行产品验收或数据库迁移。本轮建议修订规格后复审，暂缓 Apply。

### Fix 1 · Antigravity

2026-12-19T21:33:27+08:00 · `09ed9a908985`

- `I-01` · **fixed** · 引入持久 mode=stage_plan 请求锚点 Run 承载唯一 request_id、单条用户消息、附件绑定与路由计量，阶段解锁时以 work:<id> 派生目标 Run 并按当时有效连接绑定模型
- `I-02` · **fixed** · 移除 pending_routes.task 唯一约束并按 (run, route_scope=task_assign|thread_turn, message_seq) 隔离线程逐轮选路，不改写 tasks.agent_id 与兄弟 Run
- `I-03` · **fixed** · 改为仅按严格更早阶段 (stage_index < r.stage_index) 设屏障、同 Agent 优先接管/中断回答再按 seq FIFO，并在等待恢复与按 agent_id 重跑时接续同一 task_work_items
- `I-04` · **fixed** · mcp_oauth 改按 (task, agent_id, question) 活跃等待校验（不再要求全局 tasks.status=waiting），Channel 撤权仅失效对应 (task, agent_id, member, question) 等待而不删同伴检查点
- `I-05` · **fixed** · 统一自动注入与 search_history（含分页游标）的 snapshot_msg_seq 上界，并将每 Agent 的 thread_checkpoints.input_seq 已读水位与队列补充吸收解耦
- `I-06` · **fixed** · 新增单调递增 tasks.human_turn_epoch，在相同 tasks FOR UPDATE 锁下同时拦截已入队和父 Run 尚未提交的暂存 mention_agent 自主交接并校验目标活跃态
- `I-07` · **fixed** · 待选路 task_assign 任务延后至 bind_route 再入册 task_agents，同步升级 sqlite_import.py 复合主键与历史发言归属并兼容旧 thread_id:lease 分支克隆与清理
- `I-08` · **fixed** · 改为单事务 AgentOSPostgresBaseStore 在 tasks/runs FOR UPDATE 锁下原子完成租约校验、墓碑单调版本 CAS、20 MiB 配额、tool_effects 重放去重及混合 apply_patch 全成全败
- `I-09` · **fixed** · 定义选单 mention_tokens 词段按 agent_id 优先消费（不受发送前改名复用影响）、仅对非代码段剩余 @ 文本回退解析，并加入保留字与循环防碰撞 @handle 分配
- `I-10` · **fixed** · 为 MAT-01..MAT-12 隔离独立线程与一次性测试 Agent、提供 3 个单槽 Worker 支撑并行流接管、修正 FIFO 补充双向顺序/分步提交/无自身交接/精确 3 条检索词与全英文描述

### Fix 1 修订摘要与验证

针对 Review 1 提出的 `I-01` 至 `I-10`（8 项 P1、2 项 P2），已逐项对照 `src/agentos/` 现有实现完成规格修订，仅修改授权规划目录 `openspec/changes/add-multi-agent-threads/`（`proposal.md`、`design.md`、`specs/multi-agent-threads/spec.md`、`specs/task-conversations/spec.md`、`specs/agent-context/spec.md`、`specs/postgresql-storage/spec.md`、`tasks.md`、`testcases.md`）：

1. **多目标请求锚点与阶段模型延迟绑定 (`I-01`)**：多 `@` 提交在短事务内创建唯一 `mode = 'stage_plan'` 锚点 Run 持有 `(author, request_id)`、单条用户 `messages` 行、`bind_staged_attachments_locked` 附件绑定与 `router` 计量；幂等重试同时比对有序 `target_agents`（顺序变化返回 `409 request_conflict`）；Worker 持租约在事务外执行 `plan_stages` 并原子发布阶段，派生执行 Run 使用确定性 `request_id = "work:<work_item_id>"` 并在各自阶段解锁入队时解析绑定目标 Agent 当前有效主连接（`MAT-01`、`MAT-04`、`MAT-05`）。
2. **线程内逐轮选路与初次任务分配隔离 (`I-02`)**：移除 `pending_routes.task` 唯一约束，改为 `WHERE p.run = %s` 并区分 `route_scope = 'task_assign' | 'thread_turn'` 与 `message_seq`；`thread_turn` 仅检查本消息附件、仅绑定当前 Run、不覆盖 `tasks.agent_id` 或其他排队/运行中的兄弟 Run（`MAT-03`）。
3. **同阶段真正并发领取与工作项全链路接续 (`I-03`)**：`Store.claim` 阶段屏障严格限定为 `stage_index < r.stage_index`（绝不按同阶段 `r.seq` 串行化同伴）；同一 `(task, agent_id)` 按“到期租约接管 → 匹配中断恢复 → `r.seq` FIFO”排序；暂停后回答与 `POST /api/tasks/{task}/rerun`（支持可选 `agent_id`，多同伴同时失败未指定时返回 `409 ambiguous_failed_agent`）均接续原 `task_work_items` 记录并在 `tasks FOR UPDATE` 下保证下游阶段至多解锁一次（`MAT-04`、`MAT-05`、`MAT-11`）。
4. **运行态个人 OAuth 授权与精细化 Channel 撤权 (`I-04`)**：`mcp_oauth.py` 改按 `mcp_waits` + `thread_checkpoints(task, agent_id).pending_questions` + 成员当前会话访问权校验（不再因同伴运行导致 `tasks.status = 'running'` 而阻断授权）；`channels.py:reconcile_revoked_channel_waits` 移除整任务 `DELETE FROM thread_checkpoints WHERE task = %s` 与 `t.status = 'waiting'` 限制，仅精确失效失权成员对应的 `(task, agent_id, question)` 等待并保留其他 Agent 检查点与有效等待（`MAT-02`、`MAT-07`、`MAT-08`）。
5. **统一 `snapshot_msg_seq` 视图上界与分 Agent 已读水位 (`I-05`)**：自动上下文注入与 `search_history`（含签名分页游标）统一受 `run.snapshot_msg_seq`（及显式并入本 Run 的补充）约束；每 `(task, agent_id)` 的 `thread_checkpoints.input_seq` 与队列补充吸收（`runs.included_in_run`）解耦，且永不越过该 Agent 尚未执行的屏障补充（`MAT-04`、`MAT-06`、`MAT-07`）。
6. **`tasks.human_turn_epoch` 零窗口人工抢占 (`I-06`)**：每次人类新普通消息在 `tasks FOR UPDATE` 下递增 `human_turn_epoch` 并取消未启动自主项；`Store.finish` 在同一 `tasks FOR UPDATE` 锁下核对 `run.human_turn_epoch == task.human_turn_epoch` 与目标 `task_agents.active`，拦截父 Run 工具暂存但尚未提交的旧自主链（`MAT-09`）。
7. **待选路占位保护与 `sqlite_import.py` 复合键适配 (`I-07`)**：未绑定 `task_assign` 任务在 `bind_route` 前不写入占位 `general` 到 `task_agents`；`sqlite_import.py` 同步适配 `task_agents`、`task_delegate_versions(task, parent_agent, delegate)`、`thread_checkpoints(task, agent_id)`、`mcp_waits.agent_id` 与历史发言归属，兼容旧 `thread_id:lease` 分支克隆与清理（`MAT-01`）。
8. **单事务 `/shared/` 租约、墓碑 CAS、配额、重放与混合补丁边界 (`I-08`)**：通过 `AgentOSPostgresBaseStore` 在单个 `tasks/runs FOR UPDATE` 事务内完成租约校验、`tool_effects` 接管重放去重、删除墓碑单调版本 CAS（防 ABA 覆盖）、`20 MiB` 跨文件总配额串行核验、遗留私有 `/shared/` 路径冲突前缀避让，以及私有+共享混合 `apply_patch` 全成全败回滚（`MAT-10`）。
9. **词段绑定 `@` 解析与无碰撞 `@handle` (`I-09`)**：选单 `mention_tokens` 按词段绑定 `agent_id` 优先消费（不受发送前改名并被他人复用旧名影响），仅对代码段外剩余未绑定 `@` 文本做手动解析；保留 `all/here/everyone/router/system` 并用多级后缀循环消解同前缀碰撞（`MAT-01`、`MAT-02`）。
10. **手工验收用例自洽化 (`I-10`)**：隔离每例独立线程与 `MAT-02` 专用 `Temp Auditor`；验收启动器默认提供 **3 个独立单槽 Worker** 以支撑双并发流中空闲第 3 Worker 实时接管；修正 `MAT-06` 精确 3 条公开 `amber-41`、`MAT-07` 正反两种 FIFO 补充顺序、`MAT-08` 仅在助手正文提及 `@zero-tool-critic`、`MAT-09` 双窗口抢占与非自身交接目标、`MAT-10` 两次提交与 6 项原子异常回归，以及 `MAT-12` 纯英文描述。

#### 验证命令与结果
- `python3 cycle.py snapshot add-multi-agent-threads` → `09ed9a9089852b3845d937dc858b53c6398104152ea423096c092dd707f82cb2`
- `openspec validate --all --strict --no-interactive` → `Totals: 19 passed, 0 failed (19 items)`
- 静态审计脚本（`41/41` 场景在 `testcases.md` 完整覆盖、`MODIFIED` 基线标题与原有场景 100% 保留、16 条需求正文长度 `<= 485`、相对链接全部有效、规划文档零非英文 CJK 字符）与 `git diff --check` → 全部通过。
- 限制说明：当前处于 `spec` 规划阶段，尚未修改运行时代码或执行产品级集成测试。

### Review 2 · Codex

2026-12-19T21:36:20+08:00 · `09ed9a908985`

- `I-01` · **fixed** · 已核实请求锚点、唯一消息与附件、派生请求号和租约发布，连接时机另见 I-11
- `I-02` · **fixed** · 已按 Run 隔离线程选路与初次任务分配，不再批量改写兄弟 Run
- `I-03` · **open** · 同阶段并发已修正，但释放后继的 SQL 只检查 pending，首个完成者会过早冻结下游快照
- `I-04` · **open** · 撤权扫描排除了已失效但仍持有中断的等待，删除 MCP 服务后再撤权会卡住 Channel
- `I-05` · **open** · 首次领取可将后排未消费输入注入当前 Run，恢复 Run 也未明确继承原快照
- `I-06` · **open** · 抢占仅取消工作项，已生成的 queued Run 仍满足领取条件
- `I-07` · **fixed** · 已覆盖复合键导入、待选路延迟入册和旧分支兼容
- `I-08` · **fixed** · 单事务覆盖租约、墓碑版本、配额和重放，配额用例输入错误另见 I-10
- `I-09` · **open** · 同名手输与菜单词共存时缺少可定位所选词段的位置
- `I-10` · **open** · 检索命中数、并发配额、回调状态与夹具仍含不可复现的预期
- `I-11` · **open** · P1 延迟到阶段解锁才选择模型，与已接受的显式目标绑定规则冲突
- `I-12` · **open** · P1 按 Run 查询后，失败的初次自动分配无法沿用原始候选及提示
- `I-13` · **open** · P1 多个路由同时选中同一 Agent 时绕过该 Agent 的串行领取检查
- `I-14` · **open** · P2 新增的规划 Run 会被错误归到任务主 Agent

#### 仍需修订的 P1

- **I-03** [阶段释放语句](openspec/changes/add-multi-agent-threads/design.md#L79) 在每个完成回调中只筛下一阶段的 `pending` 项。A 完成、B 还在等待时，C 就会变成 queued 并按[快照规则](openspec/changes/add-multi-agent-threads/design.md#L87)冻结上下文。领取阶段再拦截 C 已经太晚，B 后来的回复不会进入其快照。请在任务锁内先核实当前工作项的 canonical Run、前一阶段全部完成且回复已发布，再一次性建下一阶段 Run 并取快照。MAT-05/11 应断言 B 等待或失败时 C 没有 Run，双成功后 C 只建一次并同时看到两份回复。
- **I-04** [撤权扫描](openspec/changes/add-multi-agent-threads/design.md#L82) 限定为 non-invalidated。[删除服务](src/agentos/mcp_api.py#L395) 会先把等待标成失效，再撤销成员权限并重启时，遗留中断就再也扫描不到，阻塞排队的 Channel 消息。这与[已接受场景](openspec/specs/event-channels/spec.md#L63)和[现有回归](tests/test_channels.py#L1965)直接冲突。按仍关联活跃中断的问题定位清理，授权入口继续拒绝失效等待。MAT-07 加入先删除服务、再撤权、重启、保留同伴等待，最后仅提升一次延迟消息。另请修正[旧等待迁移](openspec/changes/add-multi-agent-threads/design.md#L44)中 `mcp_waits.run` 的取值来源，Agent ID 不能作为 Run 外键。
- **I-05** [注入条件](openspec/changes/add-multi-agent-threads/design.md#L89) 放行快照前全部公开输入。暂停 Worker，依次接受 Alice、Bob 对同一 Agent 的两条消息，随后领取第一条时两条已经都在快照内。只在 finish 压低水位无法阻止提前投递，第二条还可能被再次注入。[恢复字段](openspec/changes/add-multi-agent-threads/design.md#L76) 也未保留原阶段上界。请区分公开历史和尚未交付的目标输入，对上下文、历史分页、恢复统一限制，保留回答与已吸收补充的明确例外。MAT-04/07 验证跨作者提示仅出现在各自合格轮次，慢同伴暂停、快同伴发布再回答时仍看不到同阶段标记，下一轮只见一次。
- **I-06** [人工抢占](openspec/changes/add-multi-agent-threads/design.md#L97) 解决了父 Run 尚未完成的窗口，但只规定取消工作项。[领取谓词](openspec/changes/add-multi-agent-threads/design.md#L71) 不检查当前工作项是否已取消。父 Run 先提交、首跳已 queued 尚未领取时，人类消息取消工作项后旧 Run 仍可执行。请同事务撤销对应未领取的 Run，或等效地封住领取和状态汇总，并保持已开始任务可接管。MAT-09 增加暂停领取、确认已建 queued Run、提交人工消息再恢复 Worker 的步骤，断言旧跳无模型或工具调用、任务不挂起。
- **I-11（新增）** [阶段解锁时选模型](openspec/changes/add-multi-agent-threads/design.md#L64) 与 [MAT-05](openspec/changes/add-multi-agent-threads/testcases.md#L107) 明确要求把提交后切换的连接用于已点名的 Architect。[主规格](openspec/specs/task-conversations/spec.md#L388) 和[现有测试](tests/test_model_connections.py#L112)要求接受显式目标输入时持久化当时的连接，下一条输入才用新连接。请为已确定的目标在接受时保存绑定并由后续阶段继承，区分真正待选路和委派，保留媒体校验。MAT-05 用独立 Agent 验证旧消息跨等待/接管仍用 v1，新消息用 v2。若要改变既有行为，应先明确产品决定并同步主规格对应的 delta。
- **I-12（新增）** [所有选路都只查当前 Run](openspec/changes/add-multi-agent-threads/design.md#L55) 遗漏首次自动分配失败后的原线程重试。新 Run 的 ID 与原 `task_assign` 行不同，且此时 roster 为空。[既有回归](tests/test_route_recovery.py#L42) 要求新 Run 继续使用初始提示和原始版本。请明确 task_assign 失败后的关联或复制机制，保留原候选、提示和媒体，thread_turn 继续独立。MAT-01 在首次路由失败后改名升级，再在原线程重试，核对仍选原版本且只入册一次。
- **I-13（新增）** [线程选路绑定](openspec/changes/add-multi-agent-threads/design.md#L57) 在领取后才确定 Agent，两个并发路由选中同一 Agent 或撞上正在运行的显式目标时，领取时的同 Agent 检查没有覆盖最终目标。[当前 Worker](src/agentos/runtime.py#L590) 绑定后直接进入图。请在绑定事务中重新检查目标占用、未决中断和顺序，必要时保留路由结果并重新排队，执行前再取目标最新检查点。MAT-03 同时让两个路由都选 Architect，并让显式 Architect 处于运行或等待，核对同一时刻只有一个图在执行，路由不重复计费。

#### 仍需修订的 P2

- **I-09** [所选词段](openspec/changes/add-multi-agent-threads/design.md#L52) 只有 ID 和词面。输入 `@Reviewer @Other @Reviewer`，仅末次由菜单选择 A，发送前 B 继承旧名。若从左向右匹配第一个同名词，会把预期的 B、Other、A 排成 A、Other、B，改变串行回退顺序。请传递并验证明确的出现序号或范围。MAT-01 同时测试手输与已选同名词、重命名、代码段与多目标顺序，并把碰撞及保留字 Agent 真正邀请到同一线程。
- **I-10** [MAT-04](openspec/changes/add-multi-agent-threads/testcases.md#L88) 后续用户请求本身含检索词，[检索会匹配用户及助手](src/agentos/context_tools.py#L762)，故不止一条命中。[MAT-06](openspec/changes/add-multi-agent-threads/testcases.md#L119) 首选提示仍写了完整标记，照抄将得四条。[MAT-10](openspec/changes/add-multi-agent-threads/testcases.md#L187) 两次都写 a.md，不能证明跨文件总量限制。[MAT-07](openspec/changes/add-multi-agent-threads/testcases.md#L135) 指定过期 state 返回 409，但[首次查找](src/agentos/mcp_oauth.py#L144)无匹配时 [one 返回 404](src/agentos/store.py#L204)。请只保留无字面标记的触发语句，分别写 a.md 与 b.md 并恢复单文件超限测试，分开已过期和已失效回调。MAT-03 的无合格候选环境需排除支持 PNG 和 PDF 的 Architect，MAT-05 切换模型需避免改动公用预设。
- **I-14（新增）** [规划锚点](openspec/changes/add-multi-agent-threads/design.md#L61) 仅执行 Router，无执行 Agent。[全量 COALESCE](openspec/changes/add-multi-agent-threads/design.md#L114) 会将其错算为主 Agent 的执行行，导致搜索和对比出现虚假归属。请限制回退到真正的旧执行记录，新规划行明确显示 Router 及其独立计量。MAT-12 先创建一次实际 Architect 执行，再运行两个并行同伴，区分规划行与三个 Agent 的执行行，核对搜索和用量只计一次。

#### 已核实的修订和范围

- **I-01、I-02** 已修正。[请求锚点](openspec/changes/add-multi-agent-threads/design.md#L61) 和 [MAT-01/04](openspec/changes/add-multi-agent-threads/testcases.md#L86) 覆盖一条用户消息、附件、重试和确定的派生请求号。[线程路由](openspec/changes/add-multi-agent-threads/design.md#L38) 与 MAT-03 已隔离候选、绑定和计量。新增问题分别针对接受时机、初次选路恢复及同目标并发。
- **I-07、I-08** 已修正。[迁移设计](openspec/changes/add-multi-agent-threads/design.md#L42) 与 MAT-01 补上复合键、待选路延迟入册和旧分支。[共享写入事务](openspec/changes/add-multi-agent-threads/design.md#L105) 与[冲突场景](openspec/changes/add-multi-agent-threads/specs/multi-agent-threads/spec.md#L91) 覆盖租约、配额、墓碑版本、接管去重和混合补丁回滚。
- 对照 `release/baseline@155e82d`，复核 Fix 1 快照 `09ed9a908985`。严格校验 19/19 通过，16 条需求、41 个场景标题、12 个用例、原有标题、链接及英文检查通过。静态复核不代表运行验收，未实施或运行拟议功能。建议修订后再判断能否进入 Apply。

### Fix 2 · Antigravity

2026-12-19T21:46:27+08:00 · `01777610100e`

- `I-03` · **fixed** · Store.finish 在任务锁下先写入回复消息并确认 stage_index <= k 全部工作项均已 completed 后，才一次性生成下一阶段 Run 与最新快照（同伴运行/等待/失败期间下游 0 个 Run）
- `I-04` · **fixed** · 撤权扫描直接关联 thread_checkpoints 活跃未决中断（覆盖删 MCP 服务先置 invalidated=TRUE 的遗留等待），并修正旧等待 mcp_waits.run 从匹配 runs.id 回填
- `I-05` · **fixed** · 提交时按本条用户消息打标 snapshot_msg_seq 并在中断恢复/接管/重跑中原样继承，统一排除后排尚未执行的排队用户输入，防止跨作者提前投递或同阶段越界检索
- `I-06` · **fixed** · 人工抢占在同一 tasks FOR UPDATE 事务内同时取消 pending 工作项与未领取的 queued agent_handoff Run（state=cancelled），并在领取与状态汇总中封堵旧纪元
- `I-09` · **fixed** · mention_tokens 携带精确代码点切片区间 [start, end)，同名手输与菜单词共存并发生改名交换时仍按原偏移位置精确解析为 [B, Perf Reviewer, A]
- `I-10` · **fixed** · 修正 MAT-04/06 触发语零字面检索词、MAT-10 单文件 >5MiB 与 a.md+b.md 跨文件 >20MiB、MAT-07 区分过期 state 404 与失效服务 409、MAT-03 排除全能预设及 MAT-05 独立 Stage Synth
- `I-11` · **fixed** · 显式目标（含多阶段后续目标）在 Store.enqueue 接受消息时即固化有效模型连接快照 bound_model_snapshot，与主规格接受时机绑定规则完全一致
- `I-12` · **fixed** · pending_routes 对 task_assign 建部分唯一索引并在 Store._start 按 p.run=%s OR (p.task=%s AND route_scope='task_assign') 查询，保留首次选路失败重试的原始候选与提示
- `I-13` · **fixed** · thread_turn 在 Store.bind_route 任务锁内落库绑定并删 pending_routes 后核查目标占用/中断/前序队列；若忙碌则无损回退为 queued，绝不并发跑同 Agent 图或重复计费路由
- `I-14` · **fixed** · stage_plan 与未绑定路由 Run 显式标识为 Router (agent_id=null)，限制 tasks.agent_id 回退仅适用于真正的升级前历史 Agent 执行记录

### Fix 2 修订摘要与验证

针对 Review 2 复核保留及新增的 10 项问题（7 项 P1：`I-03`、`I-04`、`I-05`、`I-06`、`I-11`、`I-12`、`I-13`；3 项 P2：`I-09`、`I-10`、`I-14`），已逐项对照现有代码与主规格修订 `openspec/changes/add-multi-agent-threads/`（`proposal.md`、`design.md`、`specs/multi-agent-threads/spec.md`、`specs/trace-explorer/spec.md`、`tasks.md`、`testcases.md`）：

1. **全阶段完成后再生成下游 Run 与冻结快照 (`I-03`)**：`Store.publish_stage_plan` 仅为 Stage 0 创建 `runs` 行（Stage `>= 1` 保持 `status = 'pending'` 且 `0` 条 `runs`）；`Store.finish(..., 'completed')` 在 `tasks FOR UPDATE` 下**先写入本轮公开回复消息**并更新当前 canonical 工作项为 `completed`，仅当 `NOT EXISTS (... WHERE batch_id = %s AND stage_index <= %s AND status != 'completed')` 成立时才计算包含全部前序阶段回复的 `next_snapshot_seq` 并一次性创建下一阶段 `runs` 行（`MAT-05`、`MAT-11` 显式断言同伴等待或失败期间下游阶段 `SELECT COUNT(*) FROM runs` 为 `0`）。
2. **覆盖已失效 MCP 服务的撤权清理与 `mcp_waits.run` 外键回填 (`I-04`)**：`channels.py:reconcile_revoked_channel_waits` 直接关联 `thread_checkpoints` 上仍持有活跃未消费中断的 `mcp_waits`（不过滤 `NOT w.invalidated`、不要求 `t.status = 'waiting'`），保证先删除 MCP 服务（`mcp_api.py:395` 置 `invalidated = TRUE`）再撤权并重启 Worker 时仍能清除失权成员的遗留中断并在同伴等待完成后恰好一次提升延迟 Channel 消息（兼容 `tests/test_channels.py:1965`）；同时明确 `mcp_waits.run` 从匹配的 `runs.id`（`question_id` / `waiting`）可空回填，绝不用 `agent_id` 充当 `runs` 外键（`MAT-07`）。
3. **提交打标 `snapshot_msg_seq`、恢复原样继承与未执行用户输入隔离 (`I-05`)**：单目标与 `thread_turn` Run 在 `Store.enqueue` 提交时将 `snapshot_msg_seq` 固定为本条用户消息 `own_user_msg_seq`（绝不用领取时全局 `MAX(seq)`），中断回答、租约接管和检查点重跑原样继承原阶段 `snapshot_msg_seq`；上下文注入与 `search_history`（含分页游标）对 `role = 'user'` 严格限定为“本 Run/本批次/已并入补充，或 `seq <= snapshot_msg_seq` 且所属 Run 已结清的历史消息”，杜绝暂停 Worker 期间后排跨作者输入提前注入前排 Run，也确保 Stage-0 慢同伴暂停恢复后依然看不到快同伴的同阶段输出（`MAT-04`、`MAT-06`、`MAT-07`）。
4. **工作项与已生成 `queued` Run 同事务双取消 (`I-06`)**：新普通人类消息在 `tasks FOR UPDATE` 下递增 `human_turn_epoch` 时，同事务将 `pending/queued` 自主工作项与**已生成但未领取的 `runs` 行（`trigger_kind = 'agent_handoff' AND state = 'queued'`）同步置为 `state = 'cancelled'`（`preempted_by_user`）**，并在 `Store.claim` 与总状态汇总中封堵旧纪元未领取项、保留运行中项接管收尾能力（`MAT-09` 新增 Window B 暂停领取验证 `0` 次模型/工具调用）。
5. **显式目标接受时固化模型连接快照 (`I-11`)**：对齐 `task-conversations` 主规格（`spec.md:388`）与 `tests/test_model_connections.py:112`，所有在 `Store.enqueue` 已确定的显式目标（含多阶段后续目标）均在接受消息时解析并持久化 `bound_model_snapshot`，阶段解锁、等待恢复与接管均沿用接受时的连接，提交后的连接切换仅作用于下一条新接受消息（`pending_routes` 仍在选定后绑定，`mention_agent` 在派发时绑定；`MAT-05` 使用独立 `Stage Synth` 验证旧批次用 `v1`、新消息用 `v2`）。
6. **初次自动分配 `task_assign` 失败重试连续性 (`I-12`)**：为 `pending_routes` 增加 `WHERE route_scope = 'task_assign'` 部分唯一索引，未绑定任务收到后续重试消息时仍走 `router` 阶段，`Store._start` 按 `WHERE p.run = %s OR (p.task = %s AND p.route_scope = 'task_assign')` 读取原始候选版本快照与初始提示（兼容 `tests/test_route_recovery.py:42`），绑定成功后入册一次并清理 `task_assign` 行（`MAT-01`）。
7. **`thread_turn` 选定忙碌目标时的无损重排队 (`I-13`)**：`Store.bind_route` 在 `tasks FOR UPDATE` 锁内保存选中 Agent 绑定并删除 `pending_routes`（保证路由不重复计费）后，立即核查 `(task, agent_id)` 是否正处于 `running/awaiting_children`、持有未决中断或排在更早同目标 `queued` Run 之后；若忙碌则将当前 Run 无损回退为 `state = 'queued', lease = NULL` 退出本次执行槽，待目标空闲后按 FIFO 领取并加载最新检查点（`MAT-03`）。
8. **精确偏移区间 `mention_tokens`、规划行 `Router` 归属与用例自洽修正 (`I-09`、`I-10`、`I-14`)**：`mention_tokens` 携带 `[start, end)` 代码点偏移区间以区分同句手输与选单同名项（`MAT-01` 验证 `[B, Perf Reviewer, A]` 及同线程碰撞/保留字句柄）；`stage_plan` 与未绑定路由行显式归属为 `Router`（`agent_id = null`），`tasks.agent_id` 回退仅限升级前历史 Agent 执行行（`MAT-12`）；`MAT-03/04/05/06/07/10` 全部按审查意见消除了字面检索词污染、回调状态码歧义（过期 `404` vs 失效 `409`）、同文件名重复与公共预设变更。

#### 验证命令与结果
- `python3 cycle.py snapshot add-multi-agent-threads` → `01777610100ece84bbeb42bbdc5bb67a560361b90e4817e10bd94016dbe408bd`
- `openspec validate --all --strict --no-interactive` → `Totals: 19 passed, 0 failed (19 items)`（零警告）
- 静态审计脚本（`41/41` 场景在 `testcases.md` 覆盖、`MODIFIED` 基线标题与原有场景 100% 保留、16 条需求均含 `SHALL`/`MUST` 且长度 `<= 485`、相对链接有效、零非英文 CJK 字符）与 `git diff --check` → 全部通过。

### Review 3 · Codex · 阻断 (block)

2026-12-19T21:49:14+08:00 · `01777610100e`

- `I-03` · **fixed** · MAT-05/11 与设计第 76–82 行一致，全部前序回复发布且工作项完成后才一次性建后继 Run
- `I-04` · **fixed** · MAT-07 覆盖先删服务再撤权，按活跃中断清理，保留同伴等待，旧等待外键改用 runs.id
- `I-05` · **fixed** · MAT-04 将后排用户消息排除在提交快照外，恢复保留原上界，历史搜索同样受限
- `I-06` · **open** · 窗口 A/B 已修正，窗口 C 的旧轮次运行中任务仍被第 73 行的必要领取条件排除，无法接管
- `I-09` · **fixed** · MAT-01 对相同词面按代码点区间区分手输和选中项，旧名复用后保持 B、Perf Reviewer、A 的顺序
- `I-10` · **fixed** · 检索触发语、回调结果、互斥媒体、独立模型预设与双路径配额用例已校正
- `I-11` · **fixed** · 显式目标在接受输入时保存连接，MAT-05 核对既有阶段沿用 v1、新请求使用 v2
- `I-12` · **fixed** · 未绑定任务仅沿用本任务 task_assign 候选与原提示，MAT-01 核对失败后改名重试
- `I-13` · **fixed** · MAT-03 规定锁内绑定、释放忙碌槽位并保留选路结果，重新领取后读取最新检查点
- `I-14` · **fixed** · MAT-12 区分独立 Router 规划记录与三条 Agent 执行，核对搜索和计量

**规格进入 Apply 的决定为阻断。** 当前快照 `01777610100e` 仅余 I-06 一处 P1。其余 13 项已核实。没有新增阻断项。

**I-06 的窗口 C 仍有冲突。** [MAT-09 第 4 步](openspec/changes/add-multi-agent-threads/testcases.md#L173) 要求首跳已运行、用户发新消息、首跳租约再过期时，替换 Worker 能接管原 Run，并且不再启动后续交接。[场景](openspec/changes/add-multi-agent-threads/specs/multi-agent-threads/spec.md#L78)和[设计第 108 行](openspec/changes/add-multi-agent-threads/design.md#L108)均要求保留接管能力。但 [Store.claim 的必要条件 (a)](openspec/changes/add-multi-agent-threads/design.md#L73) 对所有自主 Run 同时要求轮次相等和工作项为 queued。[现有领取入口](src/agentos/store.py#L2781)同时处理首次领取和过期接管。取 Run 轮次 1、任务轮次 2、工作项 running、租约过期，该条件为假。即便轮次仍为 1，running 也不等于 queued。按此条件没有 Worker 能接管，运行中的交接可能一直无法结束。

**最小修订和复核方法。** 在领取谓词中明确分开首次领取与已运行 Run 租约过期后的接管。首次领取继续核对当前轮次和 queued 工作项。接管应验证同一工作项仍指向原 running Run，租约确实过期，按原尝试上限恢复。旧轮次只允许收尾，禁止派生新跳。用 MAT-09 的 A、B、C 三个窗口核对暂存交接不派发、已取消队列零调用、已运行交接沿用原 Run ID 换租约并只完成一次。另核对未发生抢占时的普通接管。[已有接管断言](tests/test_worker_queue.py#L56)可作基线。

**已核实的范围。** I-01、I-02、I-07、I-08 保持关闭。I-03、I-11 的[阶段推进](openspec/changes/add-multi-agent-threads/design.md#L74)与 MAT-05/11 相符。I-04、I-05 的[等待清理与可见性](openspec/changes/add-multi-agent-threads/design.md#L83)与 MAT-04/07 相符。I-09、I-12、I-13 的[点名与路由](openspec/changes/add-multi-agent-threads/design.md#L51)覆盖 MAT-01/03。I-10、I-14 已核对 MAT-04/06/07/10/12 的检索词、配额、回调和 [Router 归属](openspec/changes/add-multi-agent-threads/specs/trace-explorer/spec.md#L19)。

基线 `release/baseline@155e82d`。完整交接历史、主规格、直接相关代码及回归断言已核对。`openspec validate --all --strict --no-interactive` 通过 19/19。16 条需求、41 个场景、12 个用例的引用及英文检查通过。另以静态样例核对点名偏移、25 种双工作项状态组合、检索词、配额和上述领取条件。尚未实现或运行产品级验收。下一步仅限 Fix 3 和末轮确认。

### Fix 3 · Antigravity · 通过 (pass)

2026-12-19T21:54:04+08:00 · `7c1128225cff`

- `I-06` · **fixed** · 在 Store.claim 中显式拆分首次领取(queued)与租约过期接管(running & lease_until<now)：首次领取要求纪元相等且工作项 queued，接管核验 w.run_id=r.id 且 w.status=running（允许旧纪元收尾并在 finish 禁发新跳）

### Fix 3 终审修订、验证证据与放行结论（`pass`）

独立评估当前阶段（`spec` 进入 `Apply` 就绪度）与已验证快照 `7c1128225cffb9f047563dba62501dfe2983911e805e74782e82354dfc74c7a9`：累计 14 项审查问题（`I-01`–`I-14`）中，`I-01`–`I-05`、`I-07`–`I-14` 共 13 项已在 Review 2/3 核实关闭；针对 Review 3 唯一阻断项 **`I-06`（Window C 及普通运行中自主交接的租约过期接管谓词冲突）** 已完成最小精确修订与验证，现无未决条件或阻塞项，Fix 3 结论为 **`pass`（通过，同意双签进入 Apply）**。

#### `I-06` 原始触发条件、修订内容与可复现验证证据

- **原始触发条件**：`Store.claim`（对照 `src/agentos/store.py:2781` `WHERE (r.state = 'queued' OR (r.state = 'running' AND r.lease_until < %s))`）同时承担首次领取与过期接管，而旧版 `design.md` 第 73 行对所有 `r.trigger_kind == 'agent_handoff'` 统一要求 `r.human_turn_epoch == t.human_turn_epoch` 且 `task_work_items.status == 'queued'`。当自主交接 Run 已进入 `running`（`work_item.status == 'running'`）且租约过期时——无论人类是否已发新消息推进 `human_turn_epoch`（Window C `1 < 2`）还是未发生抢占的普通接管（`1 == 1`）——`work_item.status == 'queued'` 与纪元相等条件均会导致接管分支为假，没有 Worker 能接管收尾。
- **最小修订位置**：
  1. [design.md](openspec/changes/add-multi-agent-threads/design.md#L70-L76)：将 `Store.claim` 明确拆分为两个互斥分支——**首次领取（`r.state == 'queued'`）**对 `agent_handoff` 要求 `r.human_turn_epoch == t.human_turn_epoch` 且 `w.run_id == r.id AND w.status == 'queued'`（领取时将 `w.status` 置为 `'running'`）；**过期接管（`r.state == 'running' AND r.lease_until < now`）**允许 `r.human_turn_epoch <= t.human_turn_epoch`，核验 `w.run_id == r.id AND w.status == 'running'` 后沿用**同一 `r.id`** 换新 `lease` 在 `<= 3` 次尝试上限内恢复执行，旧纪元（`r.human_turn_epoch < t.human_turn_epoch`）仅允许收尾并在 `Store.finish` 任务锁下将任何暂存或下游自主交接标为 `cancelled`（`preempted_by_user`）。
  2. [specs/multi-agent-threads/spec.md](openspec/changes/add-multi-agent-threads/specs/multi-agent-threads/spec.md#L75-L78)、[tasks.md](openspec/changes/add-multi-agent-threads/tasks.md#L9) 与 [testcases.md](openspec/changes/add-multi-agent-threads/testcases.md#L170-L179)（`MAT-09`）：同步补齐**未发生抢占的普通运行中 `hop 1` 租约过期接管**与 **Window A（提交前暂存拦截）、Window B（已入队未领取 `state='cancelled'` 零调用）、Window C（运行中人类抢占后租约过期，沿用原 `run_hop1` 换租约收尾一次且禁发新跳）** 的完整步骤与断言。
- **实际执行的检查与可重复复核结果**：
  1. **分支谓词真值表校验**（`.venv/bin/python` 校验 7 种关键状态组合）：
     - `('queued', expired=False, epoch 1==1, wi='queued', match=True)` → `True`（正常首次领取）；
     - `('queued', expired=False, epoch 1<2, wi='cancelled', match=True)` → `False`（Window B 已取消队列零调用）；
     - `('queued', expired=False, epoch 1<2, wi='queued', match=True)` → `False`（旧纪元未领取防御）；
     - `('running', expired=True, epoch 1==1, wi='running', match=True)` → `True`（未抢占普通接管）；
     - `('running', expired=True, epoch 1<2, wi='running', match=True)` → `True`（Window C 抢占后过期接管收尾）；
     - `('running', expired=False, epoch 1<2, wi='running', match=True)` → `False`（有效租约保护）；
     - `('running', expired=True, epoch 1<2, wi='running', match=False)` → `False`（已被替代工作项拦截）。
  2. **基线接管回归测试**：`.venv/bin/pytest -v tests/test_worker_queue.py` → **`6 passed in 1.22s`**（含 `test_expired_legacy_run_without_start_records_can_be_reclaimed` 与 `test_three_expired_leases_fail_once_and_release_the_queue`）。
  3. **OpenSpec 严格校验与全量静态审计**：
     - `python3 cycle.py snapshot add-multi-agent-threads` → `7c1128225cffb9f047563dba62501dfe2983911e805e74782e82354dfc74c7a9`
     - `openspec validate --all --strict --no-interactive` → **`Totals: 19 passed, 0 failed (19 items)`**（零警告）
     - 静态审计脚本（`41/41` 场景覆盖、`MODIFIED` 基线标题与原有场景 100% 保留、16 条需求均含 `SHALL`/`MUST` 且 `max_req_len=485`、相对链接全部有效、规划文件零非英文 CJK 字符）与 `git diff --check` → 全部通过。
- **阶段边界说明**：本次审查范围为 `spec` 规划产物就绪度，未修改任何运行时代码，产品实现与实机端到端验收将在双签完成后进入 `Apply` 与 `Verify` 阶段执行。

### 末轮签核

Review 最终确认 · Codex · 通过 · 2026-12-19T21:54:58+08:00

复核范围 · `I-06`

#### Fix 3 修复验证

- `I-06` · **确认修复** · 独立核对 design.md 第 73–74、105–109 行、任务 1.3、规格和 MAT-09，12 组静态领取样例通过。窗口 A 拦截暂存交接，B 同时取消工作项和未领取 Run，均不启动新跳。普通接管和窗口 C 均允许原工作项指向的过期 running Run 在三次上限内沿用原 ID 换租约，C 在轮次从 1 升到 2 后只收尾一次并禁止下游交接。有效租约、工作项不匹配与耗尽尝试均不能接管。严格校验 19/19 通过。

**双签通过** · `7c1128225cffb9f047563dba62501dfe2983911e805e74782e82354dfc74c7a9`

- Review sign-off · Codex · 2026-12-19T21:54:58+08:00
- Fix sign-off · Antigravity · 2026-12-19T21:54:04+08:00

# Super Agent 系统架构设计

讨论稿 · 配套[产品需求](PRD.md)与[首版 OpenSpec 技术设计](openspec/changes/archive/2026-12-08-build-agent-workspace-mvp/design.md)

## 首版部署与执行路径

首版采用网页、Python API、独立 Python Worker 和单机 SQLite。预置通用 Agent 与用户手动创建的 GitHub 阅读助手走同一条执行路径。每个 Agent 版本决定指令、模型与可用工具。

```mermaid
flowchart LR
    Web["网页 · English / 简体中文"] --> API["Python API · 登录与工作区"]
    API --> R["Router · 自动派单或 @ 点名"]
    R --> DB[("SQLite · Agent 版本、thread、run、消息")]
    API --> DB
    DB -->|领取 run| W["Python Worker · Deep Agents"]
    W -->|按 thread 保存与恢复中断| CP[("SQLite · 引擎检查点")]
    W --> Model["实际模型"]
    W -->|按版本授权| Tool["天气查询 / 公开 GitHub README / 已发布的 wheel"]
    W -->|结果、追问、工具和用量记录| DB
    API -->|WebSocket 通知有权访问的窗口| Web
```

- **账号与数据。** 管理员可为已有工作区添加独立账号。任务创建者可邀请同工作区成员加入该 thread；任务读取、回复、用量与实时通知均按参与关系过滤。API 由登录 session 识别实际发言者，原有单用户任务保留原归属。
- **实时共享。** API 观察 SQLite 中已提交的变化，通过 WebSocket 通知有权访问的窗口。网页收到通知或恢复连接时通过 HTTP 读取持久化状态。独立 Worker 产生的追问、结果与用户发言通过同一条路径到达各窗口。
- **配置到执行。** Agent 详情和 Router 共用派单接口。网页对未确认的提交复用原请求 ID。API 在同一事务中去重并写入用户输入、任务、thread 与初始执行记录。Worker 按 thread 固定版本装配指令和工具，每次核对工具调用权限。模型连接单独绑定到每条新输入：已知 Agent 时在接收消息的事务内固定连接版本，自动路由时先固定 Router 的默认连接，再在派单时固定执行 Agent 的连接。续跑沿用该轮绑定，用户下一条消息会重新读取 Agent 当前模型。修改指令、模型或启用的工具集合会发布新版本，已有 thread 沿用原版本。仅改名时更新 Agent 的显示名，派单和续跑仍按 Agent ID 定位。
- **等待与恢复。** 缺少城市时，Worker 保存待答问题、结束 run 并释放名额。GitHub 任务可立即执行，读取 README 并给出来源。用户回答原问题后，新 run 恢复同一 thread 中的消息与工具证据。按模型查看用量时，请求事件、模型回执和可计价回执分别累计。
- **双语 UI。** 网页通过文案键展示状态和错误。首次无偏好使用英文，登录页及用户菜单可切换简体中文，登录后保存账号偏好。切换仅更新界面文案，保留路由、输入草稿和原始会话内容。

## 后续跨渠道目标架构

![Super Agent 目标系统架构。上排为来源接入、Router 和异步调度，中排为执行与回传，下排为状态记录、注册表及未来的 Node.js Worker。](agentos-architecture.png)

[打开可缩放的架构图](agentos-architecture.svg)

图中各框表示长期逻辑职责。接入外部渠道后，Python 后端可承载 Web API、渠道适配、Router 和结果投递，独立 Worker 处理长任务。多个 Router run 可以由同一组后端实例执行。用户上下文按工作空间和 session 定位，Worker 可在不同任务之间复用。

现有 TypeScript 网页是 Phase 1 的浏览器模拟。上图记录早期跨渠道方案。当前 Phase 2 先接通网页、真实模型、天气和 GitHub 读取工具。GitHub 入站事件及 Telegram 接口在后续真实渠道阶段接入。图中虚线是给未来 Node.js Worker 留下的接口。

## 组件如何协作

| 组件 | 职责和输出 |
| --- | --- |
| 渠道适配器 | 将网页消息、GitHub 仓库事件和 Telegram Bot 消息转成统一事件。保留来源连接、发送者、外部事件或消息 ID、对象标识以及被回复消息的 ID。连接配置决定哪些仓库和聊天可以向哪个 Router session 送入事件。 |
| Router / Super Agent | 先按已有来源绑定定位任务。新任务按用户点名、明确触发规则，或 LLM 对用户意图和已登记能力的匹配来选择 Agent。固定版本，建立 thread，提交 run 后即可接受下一项委托。 |
| Agent 注册表 | 保存版本化定义。配置型 Agent 记录职责、skills、MCP 工具和作者配置的模型。插件型 Agent 记录能力描述、包、版本、运行时和入口。Router 读取可用定义，Worker 据此加载固定版本。 |
| 调度器 / Worker | 调度器选择支持目标运行时且装有目标版本的 Worker。Worker 取得本次事件与对应的子会话上下文，调用配置型 Agent 的通用 loop 或插件的适配器。相同 thread 的输入有序处理，不同 thread 可并行。 |
| 执行事件处理与回传 | Worker 提交追问、结果、失败或模型用量。平台更新 task 和 run，刷新网页视图，按原请求的投递地址回传。若主会话还有后续步骤，例如审查后起草回复，完成事件再触发一次 Router run。 |

## 会话与任务的归属

| 对象 | 需要保存的关系 |
| --- | --- |
| Router session | 属于一个工作空间，保存主对话，引用这个 session 派生的 thread。同一用户可以有多个 Router session。 |
| Task | 用户的一项委托，保存任务状态、父 session、首次委托的回传地址。首版一项 task 对应一条 Worker thread。 |
| Thread | 父 Router 对 Worker session 的引用。关联 task、子会话历史、固定的 Agent ID 与版本，以及插件可选的恢复引用。 |
| Run | 某个执行者针对一次输入的执行。记录触发事件、任务和执行状态。一次 run 可以包含多次模型和工具调用。 |
| 来源绑定 | 将 PR、Telegram 任务消息或网页 thread 地址关联到 task。被跟踪的对象和结果投递地址分别保存。 |
| 模型调用记录 | 归属于 task、thread 和 run。记录调用标识、供应商、实际模型以及可取得的输入和输出 token。用于按模型和任务汇总。 |

例如，同一工作空间中以「Router session、仓库 ID、PR 编号」定位 PR 跟踪任务。Telegram 以「Bot 连接、chat ID、被回复的消息 ID」定位原任务。一个私聊里可以同时委托多件事。如果要从 Telegram 继续一个已有 PR，用户显式引用该 PR，在具备访问权后再建立消息绑定。单纯接入同一个 Router，只会让两类任务出现在同一个父会话。跨用户发现并复用任务留到 Phase N。

## 后续渠道示例 · 一份 PR 如何从派单走到回传

以下示例假设试点仓库已连接，并开启「新 PR 自动跟踪」。因此这次委托的结果回到原 PR。若从网页手动委托跟踪已存在的 PR，记录的回传地址是网页原请求，Worker 会先读取已有变更和讨论。

```mermaid
sequenceDiagram
    participant GH as GitHub PR 128
    participant R as Router
    participant Q as 异步调度
    participant W as Python Worker
    participant S as 状态与回传
    participant TG as Telegram
    participant UI as 网页子会话
    GH->>R: PR opened
    R->>Q: 创建 task A、thread A，固定 pr-review 版本
    Q->>W: 领取 run A1
    W->>S: 需要确认摘要读者，提交追问与用量
    S-->>GH: 在原 PR 追问
    Note over Q,W: A1 结束，task A 等待，释放执行名额
    TG->>R: 交办发布清单
    R->>Q: 创建独立的 task B、thread B
    Q->>W: 领取 run B1
    W->>S: B 已完成
    S-->>TG: 回复 B 的起始消息
    UI->>R: 在 thread A 回答“给销售看”
    R->>Q: 命中原绑定，提交 run A2
    Q->>W: 取回 A 的历史、Agent 版本及恢复引用
    W->>S: A 的摘要与调用用量
    S-->>GH: 摘要回到 PR 128
    S-->>UI: 更新同一条 thread
```

一个 run 交付摘要后即可结束。PR 保留跟踪绑定，普通评论写入原 thread。有人向 Agent 提问、回答追问或要求更新摘要时，再沿原 thread 启动一次 run。平台接到自己刚刚发出的评论时，依据发送身份和投递记录识别回声，避免将它当作新委托。

## 插件执行契约与语言扩展

**运行方式。** 当前工作区的配置型 Agent 使用平台的通用 Python loop。后续插件型 Agent 随 Worker 安装为 Python wheel，通过 entry point 注册一个可调用入口，例如 `pr_review.agent:run`。开发者可以使用 Deep Agents 或自研 loop。适配器负责输入输出转换。SDK 首版可只提供 Python 类型和一个参考插件。

**跨进程约定建议。** 调度器和 Worker 交换可序列化的消息。Python 对象、模型客户端和已打开的工具连接由 Worker 在本地构造。下面列出首版执行和后续插件可共用的消息内容，字段命名仍可在实现时调整。

| 交互 | 最小内容 |
| --- | --- |
| 提交执行 | 工作空间、task / thread / run ID、源事件 ID、Agent ID 与版本、目标 runtime，以及本次输入或可读取的引用 |
| 调用插件 | Worker 在本地调用 `run(context, event)`，上下文提供当前身份可访问的 thread 历史和可选恢复引用 |
| 返回执行状态 | run ID、事件 ID、`needs_input` / `completed` / `failed`，以及问题、产物或错误。插件可附带下次继续所需的恢复引用 |
| 上报模型调用 | run ID、唯一调用 ID、供应商和模型、输入 / 输出 token。允许随调用发生或随结果上报，也允许字段缺失 |

**Node.js 扩展。** 第一次上线插件加载时，先登记可由 Python Worker 加载的插件。将来加入 `runtime=nodejs`、Node.js Worker 和 npm 包加载器，由调度器匹配运行时与版本。两种 Worker 使用同一套任务、结果和用量消息格式，Router 与渠道适配器都按原有任务 ID 工作。部署时保留仍有 thread 引用的旧版本，保证等待期间升级后仍可续跑。

## 模型与 token 如何统计

插件可以自行选模型，也可以在同一次 run 中切换模型。适配器从供应商响应或框架模型回调取用量。插件使用平台模型客户端时，也可以由客户端代报。例如同一个 PR 任务先由快速模型读评论，再由审查模型写摘要，任务页应有两行模型记录，并有一个已上报总量。

计量按实际调用去重。重复投递同一次调用的报告只计一次，真实重试发起的新模型调用单独计数。等待人工回复和打开网页都不会增加 token。统计范围限于平台能观察到或插件已上报的调用。完全无报告时标「未上报」，已知数据有遗漏时标「部分上报」，明确报告零用量时才显示零。供应商未披露底层模型时，展示其返回的模型或部署标识。当前网页用模拟调用记录验证这些展示规则。

## 并发、边界与实施顺序

- **会话与并发。** Router 处理一次输入，完成派单后结束本次 run。主会话保留任务引用，同时可以接受下一条委托。Worker 从队列领取 run，读取对应工作空间和 thread 的上下文。同一 thread 的新输入按顺序处理。等待人工回复时结束本次 run，哪怕只有一个执行名额，其他任务也能使用它。两项任务都需要同时执行时，Worker 池须提供至少两个可用名额。沙箱按需要运行代码或隔离文件的任务分配。
- **状态一致性。** 入口按来源事件去重，同一个 Router session 的 PR 跟踪绑定应具备唯一性。目标系统中，创建绑定与提交待执行记录应能一起成功或一起重试。结果落库后再投递，按投递 ID 识别重试。若渠道不提供幂等发送，发送成功但回执丢失时需要核对渠道记录。Phase 2 做最小关联和续跑，平台级耐久状态、重启恢复及完整故障处理在后续阶段验收。
- **权限与业务约束。** 输入、任务、会话和工具调用始终携带工作空间与调用身份。Phase 4 落实读取、参与及外部动作的授权。退款、报价审批等强约束由实际业务服务校验。插件在 Python Worker 进程内执行时属于受信任代码。
- **首次验收。** 以单机 SQLite 的待执行记录连接 Python API 和 Worker，验证真实天气与公开 README 两项任务的等待、交错完成、旧版本续跑和用量归属。模型供应商、天气服务及具体 loop 库可在实现时选择。

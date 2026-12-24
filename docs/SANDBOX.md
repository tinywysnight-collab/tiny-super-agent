# AgentOS 沙箱设计 · V1 评审稿

2026-12-22 · 2026-12-24 更新。本文记录单节点 minikube 受控试用的设计和早期实验。AgentOS 已接入可选的 OpenSandbox 执行，默认关闭。当前使用方式见 [README](../README.md#optional-sandbox-projects)，部署和离线迁移步骤见 [Kubernetes 指南](KUBERNETES.md)。

**Thread 决定谁在一起工作，SandboxWorkspace 保存项目，Sandbox 提供可以销毁的运行环境。** 开发 Agent 写好代码、启动服务后，测试 Agent 可以在同一个实例上访问 `localhost`。实例回收后，项目文件还在，依赖要重装，服务要重启。需要独立判断的审查 Agent 只接收指定版本的副本。

## 一、已确认的产品取舍

| 问题 | V1 约定 |
|---|---|
| 工作区归谁 | 一个 SandboxWorkspace 只属于一个 Thread。一个 Thread 可以有多个工作区，也可以没有。 |
| Agent 能用几个 | 同一 Thread 内一个 Agent 最多分配一个工作区。支持多人共享、单人独占、无沙箱三种分配。 |
| 跨 Thread 如何继续项目 | 从选定的项目或版本创建独立副本。原目录、活跃进程和权限留在原 Thread。 |
| 如何选择环境 | 一个预制的通用 Ubuntu Profile。Agent 可以在沙箱内按需安装依赖。暂缓 Agent 自建镜像和按 Skill 匹配环境的兼容性矩阵。 |
| Skill 如何执行 | 遵循 Agent Skills 格式，首版支持随包脚本。通用命令和 Skill 脚本统一通过 `execute` 执行。 |
| 回收时保留什么 | 完整销毁计算实例。项目文件单独保留，安装环境按需重建，公共软件包下载交给 Squid 复用。 |

## 二、组件和职责建议

```text
用户 → AgentOS API → PostgreSQL ← 无状态 Worker
                                    │  校验参与者、版本和租约
                                    │  调用 OpenSandbox SDK
                                    ▼
                        OpenSandbox Server / Gateway
                                    │  BatchSandbox Controller
                                    ▼
                         Kubernetes 上的 gVisor 沙箱
                          ├─ /workspace  项目卷，按工作区隔离
                          ├─ /skills     获准使用的只读发布版本
                          ├─ 临时根文件系统、依赖、进程
                          └─ NetworkPolicy 控制出站
                               ├─ osb-packages → 指定软件源，内存 + 缓存 PVC
                               └─ osb-squid    → 另行授权的 HTTPS 目标
```

- **AgentOS** 保存分配关系、Profile 版本、运行记录、执行租约和成果。API 从登录会话确定用户与租户。Worker 在每次操作时核对授权，按 ID 重连实例。Worker 更换后无需迁移项目。
- **OpenSandbox** 负责创建、连接、命令执行、续期和销毁。由现有控制器管理 Pod。V1 建议在 Worker 内封装 SDK 调用，复用已有服务，暂缓自研常驻 Sandbox Service 和 Kubernetes Operator。Worker 不持有通用 Pod 管理权限。
- **Kubernetes** 提供隔离运行时、资源限制、网络策略和本地卷。仅向指定的服务身份开放控制面。模型、浏览器和沙箱进程都不能指定任意镜像、挂载、代理标签或目标沙箱 ID。

## 三、关系和授权

| 对象 | 归属与约束 | 建议记录 |
|---|---|---|
| Workspace | 现有租户边界，管理员管理通用 Profile | 允许的版本、资源与网络上限 |
| Agent Version | 固定工具授权与 Skill Release | 是否允许执行、允许的 Profile 修订版 |
| Thread / Agent | 沿用 `tasks`、`task_agents`，固定参与者版本 | 可空的 SandboxWorkspace 引用，必须属于同一 Thread |
| SandboxWorkspace | 归一个 Thread，多名获授权的参与者可指向同一项 | 项目卷、来源版本、固定的 Profile 修订版、保留状态 |
| Sandbox 实例 | 工作区历次运行环境中的一个，同一时间最多一个活跃实例 | OpenSandbox ID、实例代次、状态、到期时间 |
| 执行记录 | 关联 Thread、Agent、Run、工具调用和实例代次 | 起止时间、退出码、超时、脱敏输出摘要、产物版本及结果是否确定 |

授权要同时满足租户策略、固定的 Agent Version、Thread 分配和有效的 Run 租约。绑定 Skill、加入 Thread 或被其他 Agent 提及都不会自动获得执行权。共享成员必须都能使用该工作区固定的 Profile，且允许接触同一批文件、脚本、服务与网络目标。权限不兼容时采用独立副本。

建议把配置分到三个入口。Workspace 管理员维护通用 Profile 和出站规则。Agent 编辑页决定新版本能否执行命令、绑定哪些 Skill。新建 Thread 时在参与者旁选“独占、共享、无沙箱”，侧栏展示共享成员、实例状态和上次重建时间。需要时可单独回收实例，界面明确提示项目文件仍将保留。

**共享意味着互相信任。** 两个具备沙箱 root 权限的 Agent 可以彼此影响。只读挂载可以保护源文件，但同一沙箱内无法靠提示词隔离私有 Skill、进程或已读取的数据。需要保密或独立审查时用另一个实例。成员被移除后拒绝其后续调用，涉及权限收缩时先停止旧实例，再按新授权重建。

## 四、一次协作如何运行

假设同一 Thread 中，开发与测试共享 A，审查独占 B，协调 Agent 无沙箱。

1. **分配**。创建 Thread 时记录参与者及工作区。仅聊天或阅读 Skill 时不启动 Pod。第一次调用 `execute` 时，Worker 校验授权并为 A 取得独占执行权，创建或重连沙箱。
2. **开发**。开发 Agent 将源码和锁文件写入 `/workspace`，安装依赖，启动服务并检查应用就绪。沙箱就绪和应用可访问需要分别判断。
3. **接力**。开发 Agent 调用 `mention_agent(wait=true)` 请求测试。先持久化等待状态，结束前台操作并释放执行权和 Worker。为本次接力限时保留实例，允许已声明的服务继续运行。
4. **测试**。测试 Agent 使用自己的分配获得 A 的执行权。任一 Worker 都可按实例 ID 重连并访问原服务。完成后释放执行权。开发 Agent 恢复时重新校验租约、实例代次和工作区版本。
5. **审查**。开发 Agent 明确发布待审版本。审查 Agent 在 B 读取该版本的只读副本，测试输出写到自己的目录。协调 Agent 只看经授权的结果。内置通用子 Agent 受调用方权限约束，不能绕过执行队列。
6. **回收**。等待用户时也释放执行权。超过空闲期后销毁实例并保留工作区。下次使用同一 Profile 修订版和项目卷重建，明确告知 Agent 环境已经重置。删除项目文件是单独的操作。

### 并发、故障与恢复

- 对一个工作区串行提交前台命令和文件修改。不同工作区可并行。独占执行权只约束平台调度，后台服务仍可能写文件。需要稳定版本的操作使用经过核对的独立副本。
- 用 PostgreSQL 短事务领取工作区租约并记录代次。创建、运行和发布时校验持有者与代次。网络调用放在事务外。创建超时先查找已创建的实例，避免两个 Pod 同时写同一项目卷。
- Worker 失联时，数据库租约到期无法终止旧进程。先核对旧命令状态，必要时停止旧实例并确认退出，才开放下一次写入。无法确认的副作用记为“结果未知”，禁止自动重放。旧 Worker 不能补发命令或发布成果。
- 重建后若找不到预期项目卷，明确报告恢复失败，保留原引用供检查。禁止把空目录当作恢复成功。Profile 已撤销时停止执行，等待重新授权。

## 五、通用 Profile、Skill 与依赖

**本机基线**为 Ubuntu 24.04 ARM64、gVisor、Python、venv、pip、uv、Node.js 22、npm、Git、apt 和基础命令。文档任务试验使用 2 CPU、2 GiB 内存。Profile 只需记录固定镜像、运行时、资源限制、网络策略、挂载规则和超时。具体项目、凭据、Skill 包清单与运行中的实例 ID 各自管理。

**12 月 24 日更新**。本机预载的通用镜像 `localhost/agentos-sandbox:ubuntu24-squid-office-20261224` 已包含 LibreOffice 及 Impress、Noto CJK 中文字体和 Poppler。新沙箱无需执行 apt 即可渲染演示文稿。镜像沿用 apt、pip、npm 的 Squid 配置。参见[构建与验证说明](../deploy/sandbox/README.md)。

受控试用允许沙箱内 UID 0 执行 apt。Pod 保持非特权，禁止宿主机目录直通、容器运行时套接字、Kubernetes 服务账户令牌及服务端密钥。限制资源和出站访问的规则由沙箱外执行。安装脚本也拥有沙箱内的写入能力，因此只向它提供当前任务允许接触的内容。参见 [gVisor 安全模型](https://gvisor.dev/docs/architecture_guide/security/)。

按 [Agent Skills 脚本指南](https://agentskills.io/skill-creation/using-scripts)组织版本包。AgentOS 支持预览和发布包含允许的脚本源文件及依赖清单的 Skill 压缩包。[PPTX Skill 样例](../examples/pptx/SKILL.md)可通过目录发布，绑定到 Agent 版本后由 Worker 挂载到沙箱。已固定的版本不会自动更新。

```text
pptx/
├── SKILL.md             用途、步骤、相对路径、示例和预期输出
├── scripts/
│   ├── generate.py       从 JSON 大纲生成可编辑的文字和图表
│   └── verify.py         结构校验、PDF 转换和逐页 PNG 渲染
└── requirements.txt      python-pptx 依赖
```

Agent 先读取绑定版本的说明，必要时查看脚本或 `--help`，优先使用已有依赖声明，再根据报错补齐依赖并验证。Worker 将所需的固定版本只读提供给沙箱，确保发现路径与实际执行路径一致。脚本命令相对 Skill 根目录解析，输入输出使用明确的项目路径。需要可写安装目录时复制到临时目录执行。更新 Skill 发布新版本即可，基础运行时不变时无需重建镜像。V1 不增加 `scripts.yaml`、`run_skill_script` 或自动扩权机制。

**PPTX 验收路径**为按需安装 Skill 的 Python 依赖，生成可编辑 PPTX，检查文件结构、页数、文本、数据和越界，再用预装的 LibreOffice 和 Poppler 渲染 PDF 与逐页图片检查字体和版面。可编辑的正文、坐标轴和数据标签使用微软雅黑（Microsoft YaHei）。PPTX 不嵌入字体。沙箱渲染时用 Noto Sans CJK SC 回退，PDF 嵌入字体子集。接收方缺少微软雅黑时，可用 PDF 核对版式。Worker 校验路径、类型、大小、版本及发布权限，把明确选定的文件作为不可变 Thread File 交付。保留预览供复核。工作目录中的文件不会自动向全 Thread 公开。

## 六、文件如何保存

建议将获准使用的项目文件工具和 `execute` 指向同一个 `/workspace`，确保 Agent 编辑的文件正是命令读取的版本。原有 `/shared` 文件、会话附件、私有上下文和模型检查点保留各自的访问规则。只将明确授权的输入复制或只读挂入沙箱，输出经过校验后再发布。

| 数据 | 存放位置 | 销毁 Sandbox 后 |
|---|---|---|
| 源码、锁文件、未发布的项目成果 | 每个 SandboxWorkspace 独立的项目 PVC，挂到 `/workspace` | 同一工作区重挂，可继续编辑 |
| 系统包、临时虚拟环境、缓存、进程 | 实例根文件系统与临时目录 | 清除，按需重装和重启 |
| Skill 版本 | AgentOS 管理的发布包，按授权只读提供 | 按原版本重新提供 |
| 已发布的交付物、对话和工具证据 | AgentOS 的 Thread Files 与 PostgreSQL | 依照原有 Thread 权限与保留规则读取 |
| 公共安装包 | 软件包代理的内存和独立 PVC | 可供其他沙箱复用，允许淘汰和重新下载 |

**实际落盘位置决定生命周期。** 默认 Python venv 在实例内。项目中直接运行 `npm ci` 会把 `node_modules` 写入项目目录，项目内的 `.venv` 也可能跟随 PVC 留存。建议把安装目录放入临时卷或在临时副本中构建，保留源码、依赖声明与明确选定的结果。正式集成需覆盖这个边界，不能依赖删除 Pod 清理项目卷。

## 七、网络和 Squid

沿用本机验过的 [Kubernetes NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/) 默认拒绝出站。按授权仅允许必要的服务地址和端口。gVisor 组合下由集群执行策略，项目恢复依靠独立卷，避开本次试验中不兼容的 [OpenSandbox Egress Sidecar 和根文件系统快照](https://open-sandbox.ai/guides/secure-container)。

| 入口 | 由谁使用 | 能力与限制 |
|---|---|---|
| `osb-packages` | 镜像预配的 apt、pip、npm | 指定公开源的 HTTPS 下载，限制路径和 GET/HEAD，保留签名及证书校验，缓存可复用的包文件。拒绝带凭据请求和 npm audit 的 POST。 |
| `osb-squid` | 获额外授权的 Git HTTPS 等请求 | CONNECT 按目标主机和端口放行。可克隆公开 GitHub 仓库。无法在加密隧道里限制具体仓库或保证只读，也不会缓存隧道内的包。 |

普通安装命令可沿用现有 Skill。写死外部 URL、自定义源或 Git 依赖可能绕开默认包源，仍受网络策略约束。失败时报告被拒目标，不自动开放公网。敏感项目应关闭通用代理。PoC 暂缓 Nexus、Pulp 和独立语言仓库。缓存命中仍需本地解包安装，索引可能访问上游，无法保证离线可用。

本机的 `osb-packages-cache` 申请 5 GiB，Squid 使用 4 GiB 磁盘缓存和 384 MB 内存缓存。PVC 由代理独占，底层是 [minikube 的本地目录](https://minikube.sigs.k8s.io/docs/handbook/persistent_volumes/)，位于 Podman Linux 虚拟机的 XFS 磁盘。无需分布式存储。删除该 PVC、底层卷或重建集群可能丢数据。项目卷应单独管理，重要成果及时发布或备份。

## 八、已验证的范围与交付缺口

| 本机实验 | 结果 | 适用范围 |
|---|---|---|
| OpenSandbox 创建到 SDK 可执行 | gVisor 2.56 秒、空闲约 33 MiB。Kata 15.65 秒、约 185 MiB | 同一预载 Python 镜像，各 3 次中位数。建议优先使用 gVisor，保留 Kata 供后续验证。 |
| SDK 客户端接力与回收 | 进程间重连可访问原服务，重建后从 PVC 找回文件，服务需重启。并发写入出现交错 | 早期实验只覆盖独立 SDK 客户端 |
| 出站控制 | 公开 Git 克隆、pip、npm 成功。未授权目标和未授权沙箱被拒 | 已测目标和当前集群策略 |
| 12 月 22 日旧镜像依赖重装 | 空缓存 75.40 秒，纯内存命中中位数 29.64 秒，重建 Squid 后首次安装中位数 29.73 秒 | 包含 apt、pip、npm。后两组各 3 次。每次重建后 174 个包全命中，15 个索引仍向上游校验。时间不含代理启动，未清理操作系统页缓存 |
| 12 月 24 日预装 LibreOffice 的新镜像 | 两次全新 gVisor 沙箱均完成中文三页演示文稿的生成、校验和预览。最后一次按需安装 Python 依赖 1.68 秒，生成 0.35 秒，校验和渲染 1.48 秒 | 使用独立 SDK 传入 Skill。此任务无需 apt 和 npm，与旧镜像整套安装计时的工作量不同 |
| PPTX 生成和验证 | 中文两页样例通过结构、数据、字体与渲染校验。损坏文件和越界样例被检出 | 未覆盖复杂版式和原生 PowerPoint 一致性 |

本机实验记录位于 `dist/kubernetes/`，由本地环境保留。对应目录为 `opensandbox-20261221-1107`、`squid-20261221-2018`、`pptx-check-20261222-0856`、`squid-sources-20261222-1549`、`squid-pvc-20261222-1603`。

12 月 24 日的 AgentOS 集成测试补充了真实 Worker 接力、原卷重挂、按文件生成只读评审副本、可写分支、PPTX 下载、缓存 Pod 替换和挂起任务的升级回滚。执行命令和文件交付可用受控模型复现，独立的真实模型测试覆盖命令执行和普通对话。正式验收仍需区分以下四组检查。

1. **单 Agent 闭环**。从[参与关系和版本](../src/agentos/schema.sql)鉴权，接通 Worker、`execute`、项目卷和命令回执。能重建、能拒绝越权，且重建后可验证依赖确已清理。
2. **多人接力**。按[等待语义](../openspec/specs/peer-result-waits/spec.md)验证多 Worker 互斥、等待释放、接管、超时和失联恢复。验证审查副本、移除成员、跨 Thread 和撤权场景。
3. **Skill 到交付物**。检查 [Skill 发布校验](../src/agentos/skills.py)和脚本只读挂载、路径、版本绑定。通过[项目文件工具](../src/agentos/sandbox_files.py)生成、预览并下载 PPTX，核对渲染结果和下载权限。
4. **部署验证**。处理包源地址和证书轮换，验证本地容量耗尽、控制面故障、策略失效及回收残留。当前 OpenSandbox 1.3.1 发行清单的 Kubernetes 版本范围未覆盖本机 1.37，受控试验通过仍需做版本适配和隔离验收。

## 九、请评审的默认值

| 选择 | 建议起点 | 主要影响 |
|---|---|---|
| 初始分配 | 未授权的 Agent 无沙箱。已授权的默认独占，显式选择共享。界面先支持一个共享组和多个独占工作区 | 避免新成员自动获得已有文件和服务 |
| 空闲回收 | 无活跃命令后保留 15 分钟，明确接力时限时续期。运行中的命令另设超时 | 保留短时间接力能力，长时间等待释放节点资源 |
| 项目文件保留 | 跟随 Thread，显式删除工作区时单独清理并提示影响 | 保护未发布成果，需要监测本机磁盘用量 |
| 网络默认值 | 启用内部软件包源，GitHub 等通用 HTTPS 访问另行授权 | 降低意外外发风险，使用 Git 依赖时需要额外授权 |

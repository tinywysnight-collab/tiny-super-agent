# AgentOS harness 缺口分析 — 2026-12-10

> **结论来源：本文件由 MiniMax-M4（MiniMax 的大语言模型）分析得出。**
> 它不是实测报告，也不是实现记录，而是模型在阅读 AgentOS 的运行日志、运行数据库和源码之后给出的归因结论。所有数字都来自 2026-12-10 当天对本地运行数据的读取，引用位置为当时的源码行号，可能已随实现变动。任何人复核时都应重新对照代码，而不是直接采信这里的行号。

分析对象：一个配置了 Code Assistant 的 Agent（MiniMax-M4 + GitHub MCP），在 `tiny-super-agent` 仓库的 PR #2 上做 review，反复失败；换模型、去掉 Skill 之后有一次成功，但耗时 1122 秒、消耗约 1078 万 reported input token。

## 结论摘要

| # | 缺失的 harness 能力 | 直接症状 | 后果 |
| --- | --- | --- | --- |
| 1 | 模型调用没有独立的超时 | 共享 HTTP 客户端 150 秒 read timeout | **直接失败**（主因） |
| 2 | 429 / 传输错误没有重试 | 0.4 秒内拿到 429 就结束 | **直接失败** |
| 3 | 工具报错终止整轮 | 模型看不到错误，无从换路径 | **直接失败** |
| 4 | 失败原因不分类 | 全部记成 `model_failed` | 失败不可诊断 |
| 5 | 一个阈值同时管落盘和回读 | 每轮最多拿回约 1500 token 证据 | 慢 + 贵 |
| 6 | 消息历史无上限 | 每轮重发整个上下文（平均 65k） | 二次增长 |
| 7 | 工具调用被串行化 | 一批 4 个调用逐个执行 | 慢 |
| 8 | 每次调用新建 MCP 会话 | 每个调用 7.6–8.8 秒固定开销 | 慢 |
| 9 | 非流式 + 无重试 | 超时后全部作废，重跑从零开始 | 慢 + 失败 |
| 10 | 护栏写死在一家 provider 上 | 换工具 / 换 MCP / 去掉 Skill 就失效 | 通用 Agent 用不上 |

**导致「总是失败」的是 1、2、3。** 导致「慢」和「贵」的是 5、6、7、8。4 让前三者无法被及时发现。9 放大 1 的代价。10 让这些护栏只对一种任务有效。

---

## 一、直接导致失败的三个缺陷

### 1. 模型调用 150 秒硬超时（主因）

`src/agentos/main.py:23` 建的 `httpx.AsyncClient(timeout=httpx.Timeout(150, connect=12))` 同时被模型调用复用（`src/agentos/deep_model.py:156`，非流式 `stream: False`）。运行数据库里的间隔精确对上：

| run | 最后一次 model_request → failed | 错误码 |
| --- | --- | --- |
| `831cc37d`（MiniMax-M4） | 150.12s | `model_failed` |
| `c3dca6e7` | 150.1s | `model_failed` |
| `6df1f1f3` | 150.0s | `model_failed` |

触发条件是上下文涨到 12–15 万 token 之后，单次补全超过 150 秒。`831cc37d` 里已经有一轮跑了 139.4 秒（输出 14176 token），**离超时只差 10 秒**。

**缺失的能力**：per-call timeout 与 run deadline 必须分开。一个 150 秒的传输层读超时不应该杀死一个本来还需要 10 秒就能完成的生成。

### 2. 429 限流完全没有重试

run `d980eef5` 在 0.4 秒内拿到 `model_http_429` 直接失败。模型路径上没有任何退避重试代码。

**缺失的能力**：失败分类 + 指数退避重试 + 区分「等一等会好的限流」和「额度已经耗尽、重试无意义」。

### 3. MCP 工具报错直接终止整轮

run `b90bf267` 中 `get_file_contents` 读 `openspec/changes/.../design.md` 返回 `isError`，`src/agentos/mcp_connections.py:242` 抛 `Problem`，`src/agentos/deep_execution.py:198` 转成 `BusinessToolError` 后整轮 failed（`mcp_tool_failed`）。

**模型没有机会看到错误，也就无从换个路径重试。** 这是最纯粹的 harness 缺陷：一次普通的工具失败被当成 run 级致命错误。

**缺失的能力**：普通工具失败（provider 错误、参数无效、端点不可达、源不可用）应作为该次调用的失败结果回给模型，run 继续。只有认证、授权、审批、lease 抢占这类才保持终止。

---

## 二、让失败不可诊断的缺陷

### 4. 失败原因不分类

`src/agentos/runtime.py:379` 把所有 `httpx` 错误统一记成 `model_failed`。所以界面上看不出上面三次失败其实是超时，429 也是同一个码。

**缺失的能力**：把模型调用失败分成 timeout / rate limit / authentication / content rejection / transport error，并在执行日志里记录分类和尝试次数。

---

## 三、导致「慢」的缺陷

run `831cc37d` 跑了 673 秒才失败，拆解：**模型等待 352 秒（12 次）+ 工具 170 秒（21 次）+ 最后 150 秒超时作废**。

### 7. 并行工具调用被串行化

`src/agentos/deep_graph.py:231` 的 `max_concurrency=1` 让模型一批发的 4 个调用逐个执行，每批约 32 秒。

**缺失的能力**：并发执行同一轮的工具调用，只保证 receipt 按模型声明顺序落库。

### 8. 每次调用新建 MCP 会话

`src/agentos/mcp_connections.py:222` 每次 `invoke` 都新建 httpx client + TLS + `initialize()`，结束再 DELETE 终止。实测每个 GitHub MCP 调用 7.6–8.8 秒，连返回 `0 matching files` 这种极小结果也要 8 秒；而纯 TLS 握手只要约 1 秒，说明大头是固定开销。21 次调用约 170 秒。

**这条后来已经修好了**：成功那次 run 里 MCP 只占 51 秒 / 21 次，平均 2.4 秒。

### 9. 非流式 + 超时后无重试

150 秒内没有任何字节回来，超时后全部作废，且失败后无自动重试，每次重跑都从零开始。

**缺失的能力**：重试 + 用量只按完成的那次计费（避免重试造成重复计费）。

---

## 四、导致「贵」的缺陷

成功那次 run（`df3c552f`，18:33–18:51）的数据：

| 指标 | 值 |
| --- | --- |
| 模型轮次 | 167 |
| 工具调用 | 224（`read_file` 126、`grep` 72、`get_file_contents` 13、`pull_request_read` 8、`read_skill` 5） |
| 输入 token | 10,785,286（其中 cached 7,993,694） |
| 输出 token | 81,530 |
| 总耗时 | 1122s（模型等待 1067s，MCP 仅 51s / 21 次） |

按轮次类型拆分，**90% 的 token 花在把已经取到的证据再读一遍上**：

| 轮次类型 | 轮数 | 输入 token |
| --- | --- | --- |
| 纯分页（`read_file` / `grep` / `glob`） | 147 | 9,718,539 |
| MCP 取证 | 16 | 844,208 |
| 最终回答 | 2 | 113,588 |

### 5. 一个阈值同时卡住了「写入」和「读回」

`src/agentos/deep_graph.py:92` 给 review 工具设了 `tool_token_limit_before_evict=1500`（非 review 是 20000）。这个值有两个作用：

1. 工具结果超过 1500 token → 落盘到 `/large_tool_results/`，只留 480 字符预览（`src/agentos/deep_graph.py:194`）。
2. `read_file` 的返回也被同一个 `token_limit` 截断 —— deepagents 的 `_truncate` 用 `NUM_CHARS_PER_TOKEN(4) × 1500 = 6000` 字符封顶。

所以无论模型怎么请求，**每轮最多只能拿回约 1500 token 的证据**。4556 行的 PR diff（约 55k token）至少要 40 轮，实际用了 83 次调用（59 次 `read_file` + 24 次 `grep`），最后只覆盖了 80%。

**缺失的能力**：两个独立阈值 —— 一个决定结果何时落盘，一个更大的窗口决定单次回读能拿回多少。按结果大小淘汰，不按工具身份。预览里要写清总长度和未读窗口的位置，这样短结果一次给全、长结果可以一轮批量读多个窗口。

### 6. 消息历史没有任何上限

每轮还要重发整个上下文（平均 65k token），于是成本变成 **证据量 × 上下文** 的二次增长。147 个分页回合每轮都重发 65k，这部分开销当时没有任何机制去压。

一次运行输入预算（3,000,000）只是最后一道闸：它能把那个 run 拦在 3M，但拦不住「本来只需要 100k token 的任务花了 3M」。

**缺失的能力**：压缩消息历史本身，而不只是压缩单次请求里的证据文本。压缩时必须保留 findings、证据引用、已交付覆盖、未读缺口和未决问题，保持 tool-call / tool-result 配对合法，并且不能从 store 里删掉任何 receipt。

---

## 五、结构性缺陷：护栏写死在一家 provider 上

上面这些控制项在实现里全部绑定 GitHub：

- `src/agentos/review_progress.py` 把远程读取绑定到一个 PR head 和一个 `github.com` URL；
- `deep_graph.py` 的 `review_tool()` 按 **provider 和工具名**（`pull_request_read`、`get_file_contents`、`get_check_runs`）挑证据读取器；
- `src/agentos/mcp_connections.py` 的 `catalog()` 往发现到的第三方工具定义里**注入** `review_directories` 参数和 provider 指引；
- `scoped_pr_page()` 重写该 provider 的返回结果；
- `supplemental_gap()` 提供 provider 自有的缺口标签；
- 证据淘汰阈值只对被选中的那几个工具调低；
- `src/agentos/deep_execution.py` 只对一家 provider 的操作做读失败恢复，其他任何工具失败都结束整轮。

**后果**：一个通用 Agent 只要不接 GitHub MCP、不选 review Skill，这些护栏一条都不生效。Skill 只是指导 —— 没有 Skill 也应该能完成 review；整个流程不能依赖 MCP 或 Skill 的限制。

**缺失的能力**：证据处理必须是领域中立的 Worker 能力。Worker 不应该知道任何 provider 名、工具名、URL 或文件格式。

---

## 六、这些缺口现在落在哪里

对应 OpenSpec change `bound-review-evidence-loops`（规划产物，尚未实现）：

| 缺口 | 需求（`specs/task-conversations/spec.md`） |
| --- | --- |
| 1 超时 | `Classify a failed model call`、`Retry a recoverable model call` |
| 2 无重试 | `Retry a recoverable model call`、`Back off without amplifying load`、`Separate an exhausted quota from a transient rate limit` |
| 3 工具报错终止 | `Return an ordinary tool failure to the model` |
| 4 不分类 | `Classify a failed model call` |
| 5 阈值混用 | `Bound evidence replay and expose saved results` |
| 6 历史无上限 | `Compact the conversation history`、`Compact the oldest history and keep recent turns intact` |
| 7 串行化 | `Execute a tool batch concurrently and keep receipt order` |
| 8 会话重建 | 已修（成功那次 run 的 MCP 平均 2.4 秒） |
| 9 非流式无重试 | `Retry a recoverable model call`（用量只按完成的那次计） |
| 10 provider 绑定 | `Preserve capability-owned guidance` + 两条 REMOVED（`Directory-scoped PR evidence`、`Pageable PR patches and bounded review context`） |

---

## 七、这个结论的边界

- **这不是实测报告。** 数字来自当时对本地运行数据库和日志的读取，没有重新跑过基线。要复现，需要用同一份固定输入、同一模型设置重新跑 baseline 和 candidate。
- **行号会过期。** 引用的是 2026-12-10 的源码位置。
- **只覆盖已观察到的失败。** 上面十条都来自两个 run 的证据。子上下文隔离、幂等写入、外部内容边界这三条是在此之后补进规划的，不是这两次失败直接暴露的。
- **一次成功不代表问题解决。** `df3c552f` 完成了任务，但用了 1078 万 input token、只覆盖了 80% 的 diff。完成和高效是两件事。

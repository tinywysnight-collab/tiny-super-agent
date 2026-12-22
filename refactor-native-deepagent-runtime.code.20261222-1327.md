<!-- openspec-review-cycle:v2 {"body":"dbe737426a6fff81022050c7d4ae3094630991f59a0625422a73d0c44dc725d2","branch":"refactor/native-deepagent-runtime","change":"refactor-native-deepagent-runtime","final_verdict":"block","fix_reviews":{},"include":["README.md","docs/DATABASE.md","src/agentos/api.py","src/agentos/apply_patch_tool.py","src/agentos/context_tools.py","src/agentos/deep_execution.py","src/agentos/deep_graph.py","src/agentos/deep_model.py","src/agentos/general_tools.py","src/agentos/main.py","src/agentos/mcp_api.py","src/agentos/mcp_connections.py","src/agentos/mcp_oauth.py","src/agentos/mcp_resources.py","src/agentos/media_policy.py","src/agentos/metering.py","src/agentos/model_recovery.py","src/agentos/model_stream.py","src/agentos/observability_api.py","src/agentos/pending_writes.py","src/agentos/plugin_api.py","src/agentos/plugin_host.py","src/agentos/runtime.py","src/agentos/skill_backend.py","src/agentos/static/index.html","src/agentos/static/models.js","src/agentos/static/observability.js","src/agentos/static/skills.js","src/agentos/static/strings.js","src/agentos/static/workspace.css","src/agentos/static/workspace.js","src/agentos/store.py","src/agentos/telemetry.py","src/agentos/thread_files.py","src/agentos/tool_lifecycle.py","src/agentos/watchdog.py","src/agentos/web_fetch.py","src/agentos/web_search.py","src/agentos/worker_plugins.py","tests/acceptance_general_tools.py","tests/acceptance_multi_agent.py","tests/acceptance_ui.py","tests/acceptance_watchdog.py","tests/fake_clock.py","tests/legacy_delegation.py","tests/peer_scenarios.py","tests/test_channels.py","tests/test_checkpoint_rerun.py","tests/test_context_and_conversation_tools.py","tests/test_context_tools.py","tests/test_deep_runtime.py","tests/test_delegate_configuration.py","tests/test_delegation_runtime.py","tests/test_general_tools_catalog.py","tests/test_mcp_connections.py","tests/test_metering.py","tests/test_model_connections.py","tests/test_multi_agent_threads.py","tests/test_observability.py","tests/test_postgresql_storage.py","tests/test_route_recovery.py","tests/test_scoped_instructions.py","tests/test_skills.py","tests/test_slim_review_regressions.py","tests/test_thread_files_and_patch.py","tests/test_trace_explorer.py","tests/test_watchdog.py","tests/test_watchdog_enforcement.py","tests/test_watchdog_runtime.py","tests/test_web_search.py","tests/test_worker_plugins.py","tests/test_workspace.py"],"issues":{"I-01":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"模型中间件在 facade 内手写链路执行，无 _astream 且 callbacks=[]，LangGraph 收不到 token"},"I-02":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"Router with_structured_output 丢失 settings，tool_choice 降级失效导致 route 失败"},"I-03":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"AgentOSChatOpenAI 未设置 timeout，模型 httpx 超时全部关闭"},"I-04":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"插件调用超时未按剩余 RunBudget 截断"},"I-05":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"登录失败限流可被并发请求绕过"},"I-06":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"插件同 UID 可经 /proc/ppid/environ 读取 Worker 密钥"},"I-07":{"actor":"codex","role":"fix","round":3,"status":"blocked","title":"legacy system_tools 绕过能力组校验与 files_read_required"},"I-08":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"legacy 版本映射能力组有损，编辑时静默扩大授权"},"I-09":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"web_search 代理路径绕过 512KiB 上限与状态校验"},"I-10":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"web_search 会话 GET/DELETE 405 导致整次搜索失败"},"I-11":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"上游 stream_chunk_timeout 仍开启且未归类"},"I-12":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"ModelTelemetry 仅处理 FatalRunError，取消时遗留 turn_start"},"I-13":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"stream 降级未 drain live buffer，stream 子串误匹配 upstream"},"I-14":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"planner fallback_reason 与 design 不符且未捕获 RuntimeError"},"I-15":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"Router 提示词 stage 示例括号错误"},"I-16":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"恢复时 RunBudget 重复计入降级尝试"},"I-17":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"json_reply/response_format 流式断言失败且为死代码"},"I-18":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"模型与 superseded 相关测试断言偏弱或缺失"},"I-19":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"OAuth discovery 非法元数据状态码 422 与 design 502 不一致"},"I-20":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"pip install 缺少 \u002d\u002dno-deps 与 design 不一致"},"I-21":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"插件调用最长 2x 超时、阻塞共享线程池、取消不杀子进程"},"I-22":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"uncertain 状态 UPDATE 随 raise 在同一事务内被回滚"},"I-23":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"延迟 MCP 工具校验失败回执名称与 framework/server_name 错误"},"I-24":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"所有 Problem 均被转为可恢复错误，超出 design 范围"},"I-25":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"web_search 超时后 DELETE teardown 突破 15s 截止"},"I-26":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"无 task 的旧版本在多 Agent 线程失去 mention_agent 未写入迁移说明"},"I-27":{"actor":"antigravity","role":"review","round":2,"status":"fixed","title":"grader 提示与 docstring 残留 specialist 文案"},"I-28":{"actor":"codex","role":"fix","round":3,"status":"deferred","title":"范围外残留：watchdog replay 测试探针与 schema watchdog_mode 默认值"},"I-29":{"actor":"antigravity","role":"review","round":3,"status":"fixed","title":"OperationDiscovery 沿用 SkillsMiddleware 名称落入 model.scope_middleware 内层，破坏延迟披露 MCP 工具的回执、trace 与预算估算"},"I-30":{"actor":"antigravity","role":"review","round":3,"status":"fixed","title":"非流式 _create_chat_result 未对齐 last_request_id 导致 stream_mode=messages 重复发出 AIMessage，且 build_graph 解包后漏提 model.budget"},"I-31":{"actor":"antigravity","role":"review","round":3,"status":"fixed","title":"web_search 可选背景 GET SSE 流正常 EOF 或非 405 状态码仍触发 _SearchAbort 中止成功搜索"},"I-32":{"actor":"antigravity","role":"review","round":3,"status":"fixed","title":"插件子进程启动前的槽位排队超时被误标为 pending_tool_writes uncertain，不必要地阻断断点重试"}},"mode":"code","next":"done","rejection_reviews":{},"round":3,"rounds":{"1":{"fix":{"actor":"codex","time":"2026-12-22T09:18:08+08:00","verdict":null},"review":{"actor":"antigravity","time":"2026-12-21T20:31:41+08:00","verdict":null}},"2":{"fix":{"actor":"codex","time":"2026-12-22T13:18:02+08:00","verdict":null},"review":{"actor":"antigravity","time":"2026-12-22T13:06:09+08:00","verdict":null}},"3":{"fix":{"actor":"codex","time":"2026-12-22T13:25:42+08:00","verdict":"block"},"review":{"actor":"antigravity","time":"2026-12-22T13:23:10+08:00","verdict":"block"}}},"signed_off":false,"snapshot":"e99d1bfe6999278cc3b8e6a4fb88baa74efb5a9707f87a5b5281a7143b9b3dee"} -->
# refactor-native-deepagent-runtime · Review / Fix 交接

`refactor/native-deepagent-runtime` · code · 第 3/3 轮 · **已结束 · 未双签**

| 轮次 | Review | Fix |
| --- | --- | --- |
| 1 | Antigravity | Codex |
| 2 | Antigravity | Codex |
| 3 | Antigravity · 阻断 | Codex · 阻断 |

| ID | 问题 | 当前状态 | 最近更新 |
| --- | --- | --- | --- |
| `I-01` | 模型中间件在 facade 内手写链路执行，无 _astream 且 callbacks=[]，LangGraph 收不到 token | `fixed` | Review 2 · Antigravity |
| `I-02` | Router with_structured_output 丢失 settings，tool_choice 降级失效导致 route 失败 | `fixed` | Review 2 · Antigravity |
| `I-03` | AgentOSChatOpenAI 未设置 timeout，模型 httpx 超时全部关闭 | `fixed` | Review 2 · Antigravity |
| `I-04` | 插件调用超时未按剩余 RunBudget 截断 | `fixed` | Review 2 · Antigravity |
| `I-05` | 登录失败限流可被并发请求绕过 | `fixed` | Review 2 · Antigravity |
| `I-06` | 插件同 UID 可经 /proc/ppid/environ 读取 Worker 密钥 | `fixed` | Review 2 · Antigravity |
| `I-07` | legacy system_tools 绕过能力组校验与 files_read_required | `blocked` | Fix 3 · Codex |
| `I-08` | legacy 版本映射能力组有损，编辑时静默扩大授权 | `fixed` | Review 2 · Antigravity |
| `I-09` | web_search 代理路径绕过 512KiB 上限与状态校验 | `fixed` | Review 2 · Antigravity |
| `I-10` | web_search 会话 GET/DELETE 405 导致整次搜索失败 | `fixed` | Review 2 · Antigravity |
| `I-11` | 上游 stream_chunk_timeout 仍开启且未归类 | `fixed` | Review 2 · Antigravity |
| `I-12` | ModelTelemetry 仅处理 FatalRunError，取消时遗留 turn_start | `fixed` | Review 2 · Antigravity |
| `I-13` | stream 降级未 drain live buffer，stream 子串误匹配 upstream | `fixed` | Review 2 · Antigravity |
| `I-14` | planner fallback_reason 与 design 不符且未捕获 RuntimeError | `fixed` | Review 2 · Antigravity |
| `I-15` | Router 提示词 stage 示例括号错误 | `fixed` | Review 2 · Antigravity |
| `I-16` | 恢复时 RunBudget 重复计入降级尝试 | `fixed` | Review 2 · Antigravity |
| `I-17` | json_reply/response_format 流式断言失败且为死代码 | `fixed` | Review 2 · Antigravity |
| `I-18` | 模型与 superseded 相关测试断言偏弱或缺失 | `fixed` | Review 2 · Antigravity |
| `I-19` | OAuth discovery 非法元数据状态码 422 与 design 502 不一致 | `fixed` | Review 2 · Antigravity |
| `I-20` | pip install 缺少 --no-deps 与 design 不一致 | `fixed` | Review 2 · Antigravity |
| `I-21` | 插件调用最长 2x 超时、阻塞共享线程池、取消不杀子进程 | `fixed` | Review 2 · Antigravity |
| `I-22` | uncertain 状态 UPDATE 随 raise 在同一事务内被回滚 | `fixed` | Review 2 · Antigravity |
| `I-23` | 延迟 MCP 工具校验失败回执名称与 framework/server_name 错误 | `fixed` | Review 2 · Antigravity |
| `I-24` | 所有 Problem 均被转为可恢复错误，超出 design 范围 | `fixed` | Review 2 · Antigravity |
| `I-25` | web_search 超时后 DELETE teardown 突破 15s 截止 | `fixed` | Review 2 · Antigravity |
| `I-26` | 无 task 的旧版本在多 Agent 线程失去 mention_agent 未写入迁移说明 | `fixed` | Review 2 · Antigravity |
| `I-27` | grader 提示与 docstring 残留 specialist 文案 | `fixed` | Review 2 · Antigravity |
| `I-28` | 范围外残留：watchdog replay 测试探针与 schema watchdog_mode 默认值 | `deferred` | Fix 3 · Codex |
| `I-29` | OperationDiscovery 沿用 SkillsMiddleware 名称落入 model.scope_middleware 内层，破坏延迟披露 MCP 工具的回执、trace 与预算估算 | `fixed` | Review 3 · Antigravity |
| `I-30` | 非流式 _create_chat_result 未对齐 last_request_id 导致 stream_mode=messages 重复发出 AIMessage，且 build_graph 解包后漏提 model.budget | `fixed` | Review 3 · Antigravity |
| `I-31` | web_search 可选背景 GET SSE 流正常 EOF 或非 405 状态码仍触发 _SearchAbort 中止成功搜索 | `fixed` | Review 3 · Antigravity |
| `I-32` | 插件子进程启动前的槽位排队超时被误标为 pending_tool_writes uncertain，不必要地阻断断点重试 | `fixed` | Review 3 · Antigravity |

## 交接历史

### Review 1 · Antigravity

2026-12-21T20:31:41+08:00 · `431bba8b4fcd`

- `I-01` · **open** · 模型中间件在 facade 内手写链路执行，无 _astream 且 callbacks=[]，LangGraph 收不到 token
- `I-02` · **open** · Router with_structured_output 丢失 settings，tool_choice 降级失效导致 route 失败
- `I-03` · **open** · AgentOSChatOpenAI 未设置 timeout，模型 httpx 超时全部关闭
- `I-04` · **open** · 插件调用超时未按剩余 RunBudget 截断
- `I-05` · **open** · 登录失败限流可被并发请求绕过
- `I-06` · **open** · 插件同 UID 可经 /proc/ppid/environ 读取 Worker 密钥
- `I-07` · **open** · legacy system_tools 绕过能力组校验与 files_read_required
- `I-08` · **open** · legacy 版本映射能力组有损，编辑时静默扩大授权
- `I-09` · **open** · web_search 代理路径绕过 512KiB 上限与状态校验
- `I-10` · **open** · web_search 会话 GET/DELETE 405 导致整次搜索失败
- `I-11` · **open** · 上游 stream_chunk_timeout 仍开启且未归类
- `I-12` · **open** · ModelTelemetry 仅处理 FatalRunError，取消时遗留 turn_start
- `I-13` · **open** · stream 降级未 drain live buffer，stream 子串误匹配 upstream
- `I-14` · **open** · planner fallback_reason 与 design 不符且未捕获 RuntimeError
- `I-15` · **open** · Router 提示词 stage 示例括号错误
- `I-16` · **open** · 恢复时 RunBudget 重复计入降级尝试
- `I-17` · **open** · json_reply/response_format 流式断言失败且为死代码
- `I-18` · **open** · 模型与 superseded 相关测试断言偏弱或缺失
- `I-19` · **open** · OAuth discovery 非法元数据状态码 422 与 design 502 不一致
- `I-20` · **open** · pip install 缺少 --no-deps 与 design 不一致
- `I-21` · **open** · 插件调用最长 2x 超时、阻塞共享线程池、取消不杀子进程
- `I-22` · **open** · uncertain 状态 UPDATE 随 raise 在同一事务内被回滚
- `I-23` · **open** · 延迟 MCP 工具校验失败回执名称与 framework/server_name 错误
- `I-24` · **open** · 所有 Problem 均被转为可恢复错误，超出 design 范围
- `I-25` · **open** · web_search 超时后 DELETE teardown 突破 15s 截止
- `I-26` · **open** · 无 task 的旧版本在多 Agent 线程失去 mention_agent 未写入迁移说明
- `I-27` · **open** · grader 提示与 docstring 残留 specialist 文案
- `I-28` · **open** · 范围外残留：watchdog replay 测试探针与 schema watchdog_mode 默认值

# Review 1 · 全量代码审查（code 模式）

**审查对象**：`refactor-native-deepagent-runtime`，分支 `refactor/native-deepagent-runtime`，基线 `0f343ea`（全部改动未提交，位于工作区）。
**依据**：`proposal.md`、`design.md`、`tasks.md`、`testcases.md` 和 13 个 delta spec，对照实际代码、调用方和测试断言。
**本阶段要回答的问题**：实现是否满足变更要求，能否进入 Verify。

## 已执行检查

| 检查 | 结果 |
|---|---|
| `uv run ruff check src/ tests/` | 通过 |
| `uv run mypy --strict src/` | 49 个文件，无问题 |
| `uv run pytest tests/ --cov=src/agentos` | 518 passed（343s），总覆盖率 87% |
| 只读探针 | 用 `uv run python -` 搭配 MockTransport，复现了 I-02、I-03、I-09、I-10、I-17、I-25 |

**未执行**：`tests/acceptance_*.py` 多进程验收、真实模型 live 验收、Linux `/proc` 场景（I-06）。

## 总体判断

P0 安全项（插件环境变量清理、MCP/OAuth SSRF、登录限流、`pending_tool_writes` 栅栏）的主体已落地。`ToolLifecycleMiddleware`、`build_scope_middleware`、能力组、单模式 Watchdog 和 stage_plan 子集的结构也基本正确（逐项核实清单见文末）。

但还有 **10 个 P1**，分布在模型层、Router、web_search、插件隔离、登录限流和能力组兼容这几处，目前不满足进入 Verify 的条件。

---

## P1（必须修复）

### I-01 模型中间件没有接入 Deep Agents 中间件栈，facade 没有 `_astream`，LangGraph 和回调拿不到 token

**位置**：[deep_model.py#L2326-L2386](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L2326-L2386)、[#L2441-L2733](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L2441-L2733)

**触发**：任何 Agent turn。

**证据**：
- `MeteredChatModel(BaseChatModel)` 在 `_agenerate` 里用手写的 `_run_model_middleware_pipeline` 依次执行 Telemetry → Resilience → Retry → Hydration。传入的 `ModelRequest` 是 `state={"messages": ...}`、`runtime=None`。
- 最内层调用写死了 `config=RunnableConfig(callbacks=[])`。
- facade 本身只实现了 `_agenerate`，没有 `_astream`（`_astream` 只在 L1068 的 `AgentOSChatOpenAI` 上）。

**影响**：
- design 决策 1.3 写的是 “Native `_astream` emits AIMessageChunks directly to LangGraph and callbacks”，proposal 写的是 “native `_astream` token streaming ... work”。实际上 `graph.astream(stream_mode="messages")` 和 LangChain 回调仍然收不到 token。
- 中间件组合本应由 `create_agent` 完成，这里又手写了一套，与“使用内置功能、不重复造轮子”的目标相反。
- `deep_model.py` 从约 1.4k 行增长到 2.7k 行；src 净增约 1.4k 行，proposal 写的是 “cuts thousands of lines”。

**修正方向**：二选一。
1. 把这四个中间件放进 `build_scope_middleware` 的 Agent 中间件列表，模型直接传 per-scope 的 `AgentOSChatOpenAI`。
2. 保留 facade，但实现 `_astream` 并透传 `run_manager`/callbacks，同时在 design 里如实记录偏离及原因。

**回归测试**：`graph.astream(..., stream_mode="messages")` 至少收到一个 `AIMessageChunk`；自定义 `AsyncCallbackHandler.on_llm_new_token` 被调用。

### I-02 Router 结构化输出路径丢失调用参数，`tool_choice` 降级永远不生效

**位置**：[deep_model.py#L2343-L2352](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L2343-L2352)

**触发**：provider 对强制 `tool_choice` 返回 400。

**证据**：`with_structured_output(include_raw=True)` 返回 `RunnableMap(raw=llm) | parser`，而 `RunnableParallel.ainvoke` 不会把 `**settings` 透传给子步骤。探针显示请求体里仍带着 `tool_choice`，且 `stop: None`。

**影响**：
- 降级重试发出的是同一个请求，第二次 400 被归类为 `content_rejection` 并转成 `FatalRunError`，还多消耗一次预算。
- `route()` 没有兜底，直接失败。这是回归：基线 Router 不带 tools。

**修正方向**：`req.model.bind(**settings).with_structured_output(...)`，或者先 `ainvoke(msgs, **settings)`，再用 `PydanticToolsParser` 解析。

**回归测试**：第一次返回 400 “tool_choice not supported”，第二次返回有效的 tool call；断言第二次请求体不含 `tool_choice`，且 `route()` 成功。

### I-03 模型调用的 httpx 超时被全部关闭

**位置**：[deep_model.py#L771-L790](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L771-L790)

**证据**：`request_timeout` 没有设置，`AsyncOpenAI.timeout=None`，请求的 `extensions['timeout']` 全部是 `None`。`main.py` 中配置的 `httpx.Timeout(150, connect=12)` 被忽略。

**影响**：非流式调用、连接黑洞或连接池等待会一直挂到 `max_run_seconds`（基线是 150s/12s）。

**修正方向**：在 `create()` 里传入 `timeout=http.timeout`。

**回归测试**：断言流式和非流式请求的 `extensions["timeout"]["read"] == 150`。

### I-04 插件工具调用的超时没有按剩余 `RunBudget` 截断

**位置**：[deep_execution.py#L1099](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_execution.py#L1099)、[runtime.py#L115](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/runtime.py#L115)

**证据**：`WorkerPlugins.call(..., timeout=...)` 已支持超时参数，但 `Adapter.call` 和 graph 都没有传。

**影响**：design 要求 “30s tool call capped by remaining RunBudget”；实际可以越过 `run_deadline` 最多 30s。

**修正方向**：把 `budget.deadline - time.monotonic()` 一路传到 `plugins.call`。

**回归测试**：deadline 约 0.5s 时调用 `hang_forever`，断言 2s 内失败。

### I-05 并发请求可以绕过登录失败限流

**位置**：[api.py#L337-L366](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/api.py#L337-L366)

**证据**：`login_limiter.check()` 在获取 semaphore 之前执行，拿到 slot 后不再复检；`record_failure` 要等 scrypt 结束才写入。

**影响**：一个突发并发可以对同一账户尝试 80 次以上，而规定上限是 5 次（单 IP 10 次）。

**修正方向**：拿到 slot 后再 `check()` 一次；更好的做法是在 limiter 内部、持锁登记一次“进行中”的尝试。此外可以考虑 IPv6 按 /64 分桶、增加按用户名的全局限流。

**回归测试**：同一客户端并发 20 次错误密码，断言 `password_hash` 调用次数不超过 `LOGIN_MAX_ACCOUNT_FAILURES`，其余请求返回 429。

### I-06 插件仍然可以从父进程读到 Worker 密钥

**位置**：[worker_plugins.py#L73-L86](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L73-L86)

**触发**：wheel 执行 `open(f"/proc/{os.getppid()}/environ")`（Linux），或在 macOS 上用 `sysctl KERN_PROCARGS2`。

**影响**：`env={}` 只清理了子进程自己的环境。插件和 Worker 是同一 UID，父进程就是 Worker，所以 ND-01 “secret-inspection wheel” 威胁并没有被消除。

**修正方向**（任选其一）：
- Linux 上对 Worker 设置 `prctl(PR_SET_DUMPABLE, 0)`，并把 `cwd` 设为插件目录；
- 用独立 UID 或沙箱运行插件；
- 或在 README/spec 中明确写出“仅限可信 wheel”的限制。

**回归测试（Linux）**：wheel 读取父进程的 environ，断言读不到 `AGENTOS_`。

### I-07 旧的 `system_tools` 字段绕过了能力组约束（包括 `files_read_required`）

**位置**：[store.py#L2507-L2517](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/store.py#L2507-L2517)、[api.py#L201](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/api.py#L201)

**触发**：`{"system_tools":["write_file"]}` 或 `["web_fetch"]`。

**影响**：
- 任意子集都能保存，不会按组展开，也不会自动加上 core 工具；读回时显示为 `capability_groups:["files_write"]`。
- 违反 spec “Invalid combinations SHALL return HTTP 422” 和 design.md L97。
- `tests/test_general_tools_catalog.py:204,378` 把这种错误行为固化成了预期。

**修正方向**：只接受恰好等于某个合法组合展开结果的 `system_tools`；或者先反推出组，再走同一套校验；或者从 `Definition` 中移除该字段。

**回归测试**：`["write_file"]` 返回 422 `files_read_required`，`["web_fetch"]` 返回 422（或被规范化为完整的组），且不创建新版本。

### I-08 旧版本读成能力组时有损失（含任一工具即视为整组），编辑后会悄悄扩大授权

**位置**：[general_tools.py#L415-L422](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/general_tools.py#L415-L422)、[workspace.js#L1939-L1945](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/static/workspace.js#L1939-L1945)

**触发**：`system_tools IS NULL`（旧版默认基线）或部分授权的旧版本，管理员在编辑器里勾选任意一个组。

**影响**：
- 详情页高报授权：显示整组都已授予，实际只授予了部分工具。
- 保存时提交的 `capability_groups` 会把每个组完整展开，额外授予 `apply_patch`、`export_file`、`rename_thread`、`sleep` 等，管理员看不到任何提示。

**修正方向**：暴露 partial 状态（例如 full/partial/off），UI 显示半选并在扩大授权前提示；或者对旧行做显式迁移。至少要求“全部工具都在”才算整组启用。

**回归测试**：种一条 NULL 行，`GET /api/agents` 能看到 partial 状态；UI 切换 `web` 时出现扩大授权的提示。

### I-09 设置 `AGENTOS_WEB_SEARCH_PROXY` 后，512 KiB 上限以及状态码/Content-Type 校验全部失效

**位置**：[web_search.py#L137-L151](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L137-L151)

**证据**：走代理的请求由 `client._mounts` 处理，绕过了被包装的 `_transport`。探针显示代理路径的 transport 是 `AsyncHTTPTransport`。

**影响**：这是回归。基线无论是否走代理都会限制大小。

**修正方向**：`transport=_BoundedSearchTransport(httpx.AsyncHTTPTransport(proxy=proxy))`。

**回归测试**：代理路径下返回超大响应，断言得到 `search_unavailable`。

### I-10 MCP 会话的 GET/DELETE 返回 405 会导致整个搜索失败

**位置**：[web_search.py#L108-L110](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L108-L110)

**证据**：`_SearchAbort(BaseException)` 越过了 MCP 客户端对 GET 流和 `terminate_session` 的 `except Exception`。探针：GET 405 或 DELETE 405 时，即使结果已经拿到，也会变成 `search_unavailable`。现有测试只用 204 应答，没有覆盖这种情况。

**修正方向**：状态码和 Content-Type 的中止逻辑只作用于 POST；或者设置 `terminate_on_close=False`。

**回归测试**：对带 session id 的握手测试参数化 GET 405 / DELETE 405，断言仍然返回结果。

---

## P2（建议修复）

| ID | 问题 | 位置 | 修正方向 / 回归测试 |
|---|---|---|---|
| I-11 | 上游 `stream_chunk_timeout`（120s）仍然开启，先于自有计时器触发时抛出裸 `TimeoutError`，既不重试、不回退，也没有失败 span | [deep_model.py#L779-L790](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L779-L790)、[#L1113-L1115](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1113-L1115) | 设置 `stream_chunk_timeout=None` |
| I-12 | `ModelTelemetryMiddleware` 只处理 `FatalRunError`；遇到 `CancelledError`（兄弟任务取消）或 `ValueError` 时，UI 会留下没有 `turn_end` 的 `turn_start` | [deep_model.py#L1994-L2011](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1994-L2011) | 增加 `except BaseException` 分支：记录失败 span 并 `abort_and_drain`；测试：流式中途取消子 Agent |
| I-13 | stream 降级时把 live buffer 直接置空而没有 drain；`"stream" in err_body` 还会误匹配 `upstream` | [deep_model.py#L1213](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1213)、[#L1450-L1464](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1450-L1464) | 降级前先 drain；改为更精确的匹配规则 |
| I-14 | planner 的 `fallback_reason` 与 design 的 `parallel_error_fallback` / `invalid_stage_plan_fallback` 不一致；`RuntimeError`/`AssertionError` 没被捕获，导致 stage plan 不会发布 | [runtime.py#L584-L592](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/runtime.py#L584-L592) | 对齐 reason 代码，并统一兜底 |
| I-15 | Router 提示词里的示例多了一层 `[[`，会诱导模型输出三维数组 | [runtime.py#L297](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/runtime.py#L297) | 修正示例 |
| I-16 | 恢复运行时，`RunBudget.from_run` 会把能力降级的那次尝试重复计入 | [deep_model.py#L220-L226](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L220-L226)、[#L1426-L1464](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1426-L1464) | 降级尝试也写 `model_attempt_failed` 事件 |
| I-17 | `json_reply` / `response_format` 在流式下会断言失败；`json_reply` 和 `timed_completion` 已经没有调用方 | [deep_model.py#L2637-L2648](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L2637-L2648) | 删除死代码，或改走非流式 |
| I-18 | 测试偏弱：`test_metering.py:26-34` 只断言 `cls is not None`；sticky fallback 测试用 402，与 cooldown 无法区分；router/stream 降级没有覆盖；superseded 用例没有断言零回执和 run 终态 | [test_metering.py](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_metering.py)、[test_context_tools.py#L92-L169](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_context_tools.py#L92-L169) | 补齐断言和用例 |
| I-19 | OAuth discovery 非法元数据返回 422，design 写的是 502 | [mcp_oauth.py#L78-L197](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/mcp_oauth.py#L78-L197) | 统一状态码；规划文档在 code 模式下只读，因此改代码，或在 verify 时记录偏离 |
| I-20 | `pip install` 没有加 `--no-deps`，而 design/tasks 要求 `--no-deps --no-index`（README 与代码一致） | [worker_plugins.py#L117-L135](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L117-L135) | 加上 `--no-deps`，或保留现状并说明理由（缺依赖时安装期就确定性失败） |
| I-21 | 插件调用最长可达 2× 超时（semaphore 等待 + `communicate`）；阻塞在共享的 `to_thread` 池中，可能饿死 `store.renew`；任务被取消时不会杀掉子进程组 | [worker_plugins.py#L71-L79](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L71-L79) | 从总超时里扣除等待时间；非阻塞获取 slot；取消时 killpg |
| I-22 | 把状态改为 `uncertain` 的 UPDATE 与随后的 `raise` 在同一事务内，总会被回滚 | [pending_writes.py#L180-L286](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/pending_writes.py#L180-L286) | 先提交再抛出 |
| I-23 | 延迟加载的 MCP 工具参数校验失败时，回执用的是 wire 名，`framework=True`，没有 `server_name`，因此 grader 看不到 | [deep_graph.py#L422-L498](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L422-L498) | 从延迟工具表解析元数据，并读取 `server_name` |
| I-24 | 任何工具抛出的非 superseded `Problem` 现在都被转成可恢复错误；design 只要求转换 `ToolProblem` | [deep_graph.py#L376-L380](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L376-L380) | 确认是否有意为之，或收窄为只转换 `ToolProblem` 和 `RecoverableToolError` |
| I-25 | 超时后 session teardown 发出的 DELETE 让 15s 截止时间被突破（探针测得 1s 截止时总耗时 5.01s） | [web_search.py#L199-L210](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L199-L210) | `terminate_on_close=False`，或用剩余时间限制 DELETE |
| I-26 | 钉住的旧版本如果没有 `task`，在多 Agent 线程中会失去 `mention_agent`，但迁移说明里没有提 | [deep_execution.py#L1300-L1302](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_execution.py#L1300-L1302) | 在 README/DATABASE 的迁移说明中写明 |
| I-27 | 发给模型的 `_GRADER_FS_HINT` 以及两处 docstring 仍然提到 specialist | [deep_graph.py#L124](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L124) | 改成 `general-purpose` helper |
| I-28 | 范围外的残留：`tests/watchdog_acceptance_controls.py` 仍有已退役 replay 端点的探针；`schema.sql` 中 `worker_heartbeats.watchdog_mode DEFAULT 'observe'` 与新默认值不一致 | `tests/watchdog_acceptance_controls.py:1265-1410`、`schema.sql:856-861` | 这两个文件不在本轮 include 范围，Fix 只能 deferred，或另行处理 |

---

## 已核实正确

- **1.1**：25 MiB 流式上限和 413 响应；子进程环境变量已清理；`start_new_session` + `killpg`；60s/30s 超时；`BoundedSemaphore(4)`；RLIMIT 限制。
- **1.2**：MCP discovery、会话、OAuth 元数据和 token 请求全部经过固定 IP 的 transport，`follow_redirects=False`；能防 DNS rebinding，并处理 IPv4-mapped、6to4、Teredo、十进制和十六进制 IP；loopback 访问受 `deployed()` 和 `AGENTOS_MCP_ALLOWED_HOSTS` 限制；pinned issuer 在请求 AS 之前校验；RFC 8414 校验；`prepare_token_auth`。
- **1.3**：semaphore(4) 等待 2s 后返回 429 并带 `Retry-After`；LRU 有内存上限；只信任可信代理的 XFF；用 dummy scrypt 防用户枚举。
- **1.4**：`complete_write`、`release_write`、`mark_uncertain` 都加了租约检查和 `state='pending'` 条件，所有调用方已同步；zombie Worker 和 409 测试的断言有效。
- **2.x**：private 覆写方法的签名与 1.8.8 一致；`use_responses_api=False`、`max_retries=0`、`stream_usage=True`、显式 profile；`reasoning_content` 能提取并回传；缓存 token 归一化；TTFT 计时器会真正关闭底层流；每个 scope 一个实例；重试次数没有叠加；单处计费；`FatalRunError` 已与 `GraphBubbleUp` 解耦，能取消兄弟任务；checkpoint 中没有 base64；Compact 委托给上游实现。
- **3.x**：中间件顺序符合设计（ToolLifecycle 在 ToolError 外层）；interrupt 在恢复前不写回执；自回执的工具不会重复写；superseded 会转成 `FatalRunError`；错误 JSON 形状与基线一致；gp scope 排除了 main-only 工具；`task` 关闭时不编译子图；OperationDiscovery 按轮次去重 call id；去掉了 `alist` 全量扫描；rubric 工具缓存；阻塞调用已移出事件循环。
- **4.2**：子集校验与兜底逻辑正确；未调度的 planning 条目标记为 `delegated_to_lead`，所有 stage gating 都排除了它；摘录不超过 5 条、只取公开消息。
- **5.x**：5 个组共 18 个工具，加 4 个 core 工具；create/update/[] 的语义正确；能拒绝 `visible_system_tools`、`watchdog_mode`、`read_todos`；specialist 运行时已移除，历史记录保留；Watchdog 默认 `enforce`；replay 端点和 drift 提示已删除；`FakeMonotonicClock` 已移到 tests；UI 中英文 key 对齐，`files_write` 会联动锁定 `files_read`。

## 第 2 轮需要重点复查

I-01 至 I-10 的修复，以及每项修复附带的回归测试；I-01 的修复要注意不能破坏 TurnLiveBuffer 和脱敏链路。

### Fix 1 · Codex

2026-12-22T09:18:08+08:00 · `048023ee3c84`

- `I-01` · **fixed** · 主图、general-purpose 和评分器接入原生模型与中间件，图流与回调均收到两段内容，ID 一致且只计一轮。
- `I-02` · **fixed** · 在 with_structured_output 绑定调用参数，400 重试移除 tool_choice，仍保留 schema 并选中目标。
- `I-03` · **fixed** · 透传四项 HTTP 超时，流式及非流式请求均实测 connect=12、read/write/pool=150。
- `I-04` · **fixed** · 插件调用继承单次运行截止时间，适配器按剩余时间及 30 秒上限取小，0.5 秒预算回归通过。
- `I-05` · **fixed** · 在密码校验前加锁预留进行中的尝试，并发 20 次同账户错误密码最多执行 5 次哈希，IPv6 /64 和窗口恢复通过。
- `I-06` · **fixed** · Linux 插件 Worker 在加载插件前关闭 dumpable，隔离进程的父环境访问从允许变为拒绝。README 明确只可部署可信 wheel。
- `I-07` · **blocked** · 已拦截零散授权、缺少读取依赖和旧搜索别名绕过。用户要求保留范围外 3 份文件，7 个旧授权测试仍失败，需另行迁移后重验。
- `I-08` · **fixed** · 按整组和部分授权分开投影，旧版本编辑保留原授权，界面半选并在变更前确认。API 和浏览器回归通过。
- `I-09` · **fixed** · 代理与直连共用受限传输，代理响应超过 512 KiB 时返回 search_unavailable。
- `I-10` · **fixed** · 搜索不再要求会话 DELETE，允许可选 GET 返回 405，JSON 与 SSE 握手均能取得结果。
- `I-11` · **fixed** · 已关闭 SDK stream_chunk_timeout，保留受测的首 token 与流停滞计时器。
- `I-12` · **fixed** · 子 Agent 取消和 ValueError 均结束实时缓冲并写错误 span，保留原异常传播。
- `I-13` · **fixed** · 降级前排空实时缓冲并按参数名匹配，upstream 不会误触发 stream 降级。
- `I-14` · **fixed** · 规划异常与非法输出使用约定的两种 fallback_reason，运行错误、断言、超时和损坏输出均验证了并行兜底。
- `I-15` · **fixed** · 串行接力提示改成二维数组，多 Agent 用例断言实际发出的提示结构。
- `I-16` · **fixed** · 能力降级记录对应 request_id 的 model_attempt_failed，冷恢复时保留真实尝试数并消除输入估算重复。
- `I-17` · **fixed** · 移除 json_reply 和 timed_completion，原观测测试直接调用原生模型，JSON 响应改用非流式路径。
- `I-18` · **fixed** · 用真实图流、非配额粘性回退、Router、流降级和换租回归替换弱断言，保留唯一 superseded 审计行。
- `I-19` · **fixed** · 复核并验证已有修复，OAuth 发现阶段非法元数据和 issuer 不匹配均返回 502。
- `I-20` · **fixed** · 离线安装显式带 --no-deps 和 --no-index，独立 pip check 保留缺失依赖的失败诊断。
- `I-21` · **fixed** · 使用异步子进程并统一限制排队与执行耗时，取消后终止进程组并回收，真实挂起进程回归通过。
- `I-22` · **fixed** · 复核并验证已有修复，在事务提交后抛出结果未知错误，三条查重路径均持久化 uncertain。
- `I-23` · **fixed** · 延迟 MCP 校验失败从工具表恢复逻辑名、服务名和远程名，回执 framework=False。
- `I-24` · **fixed** · 仅显式可恢复错误转为工具消息，普通存储 Problem 继续传播，superseded 中止调用。
- `I-25` · **fixed** · 关闭搜索会话的退出 DELETE，缩短的 150 毫秒截止测试在 0.8 秒内结束，未等待模拟的 1 秒清理。
- `I-26` · **fixed** · README 补充旧版本未授权 task 时无法使用 mention_agent 及新线程迁移方法。
- `I-27` · **fixed** · 评分器提示和两处作用域说明已移除旧 specialist 运行时措辞。
- `I-28` · **deferred** · 两个文件均不在 edit_paths，需在 Verify 前另行移除回放探针、对齐心跳默认值，并分别验证新建和升级库。

**第 1 轮修复结果**　基线 `0f343ea`，分支 `refactor/native-deepagent-runtime`。26 项已修复并验证，I-07 的测试迁移受范围限制，I-28 待另行处理。当前全量测试仍有 7 项失败。未改动 OpenSpec 计划、验收条件或范围外文件。

#### I-07 的剩余工作和 I-28

已复现并修正旧 `system_tools` 任意子集以及通过外部 `tools` 旧别名追加搜索的入口。显式列表必须精确匹配一组合法展开，空数组仍允许。无读取授权的写入返回 422 `files_read_required`，仅 `web_fetch` 返回 422 `invalid_tool`，不新建版本。旧行按原授权运行。用户要求严格保持交接范围，以下 3 个文件保持不变。7 个失败都在测试准备阶段触发。

| 文件 | 失败用例 | 原因和复验条件 |
| --- | --- | --- |
| `tests/test_mcp_resources_and_images.py` | `test_mcp_resource_discovery_identity_generations_and_thread_banner`、`test_mcp_resource_runtime_pagination_templates_consent_isolation_and_stale_identity`、`test_mcp_image_output_delivery_export_invalid_terminal_replay_and_drop_uncertainty` | 3 处 Agent 定义仍单独授权 read_file、tool_search 或 export_file。迁移后复验资源隔离、分页和图像导出。 |
| `tests/test_media_policy.py` | `test_staging_submission_and_router`、`test_assignment_rechecks_selected_revision`、`test_pending_media_cannot_restore_removed_candidate` | 共用的 agent 创建函数仍提交仅含 read_file 的数组。迁移后复验分派和版本校验。 |
| `tests/test_web_fetch_and_evidence.py` | `test_offline_current_time_and_independent_fetch_search_selection` | save_agent 拒绝 web_fetch + current_time。需以预升级版本复现独立授权，保留禁止搜索的断言。 |

在 Verify 前另行授权迁移并重跑 7 项和全量套件。I-28 的 `tests/watchdog_acceptance_controls.py` 仍在第 1265、1409 行访问退役回放接口，`src/agentos/schema.sql` 仍将心跳列默认设为 observe。原有 Worker 显式写入 enforce，不能替代数据库默认值验证。后续应移除旧探针，验证回放接口不可用、新库及升级库心跳默认值一致。

#### 定向证据

- 模型与路由（I-01 至 I-03、I-11 至 I-18）。`tests/test_metering.py` 先复现图流为空、超时全为 None、Router 重复 400、降级恢复预算重复和缺失 turn_end。现在原生图和回调均收到两段内容，消息 ID 与检查点一致。Router 第二次请求保留工具 schema，去掉强制选择。恢复后按两次尝试和一次实际输入结算。非配额连接失败验证后续直接使用备用模型。评分器的结构化工具经回归补入校验，结果传回框架，断点恢复和修订复验通过。
- 租约和工具（I-18、I-19、I-22 至 I-24）。沿用并验证中断前的 OAuth 和 uncertain 持久化修复。`tests/test_checkpoint_rerun.py` 覆盖 check、chain、reserve，`tests/test_context_tools.py` 覆盖延迟校验、异常传播和抢租。依据 `docs/DATABASE.md` 和 task-conversations 规范，迟到的真实调用需要保留 1 条 superseded 审计行，有效回执为 0，新租约保持 running，原 Worker 不发起下一轮。
- 登录与插件（I-04 至 I-06、I-20、I-21）。并发错误登录由 20 次哈希降至不超过 5 次。验证插件拒绝缺失依赖、等待槽位超时、挂起调用与取消回收。用本地 Linux 虚拟机、空环境加合成标记的独立测试进程检查环境文件打开权限，调用同一保护函数前允许，调用后拒绝，未读取文件内容。非 Linux 仍限可信 wheel，未验证独立 UID 沙箱。
- 用户界面与搜索（I-08 至 I-10、I-25 至 I-27）。验证旧 NULL/部分授权保留、编辑器半选和取消确认、搜索代理上限、会话 405、退出时限及双语界面。README 说明旧版本的协作约束。已确认 deep_graph.py 无遗留 specialist 提示。

#### 验证记录

- `uv sync --locked`、`uv run ruff check src/ tests/`、`uv run mypy --strict src/`（49 个文件）、`uv build`、`git diff --check`、两处 JavaScript 语法检查及严格 OpenSpec 校验均通过。
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` 为 535 通过、7 失败，总覆盖率 85%。随后仅刷新前端静态资源引用的内容哈希，重建并重跑 `uv run pytest tests/acceptance_ui.py`，92 项全部通过。最终快照下重跑模型、路由、插件、搜索、授权、OAuth、租约和评分恢复等定向测试，217 项全部通过。
- 独立临时测试 schema 中，`tests/acceptance_general_tools.py`、`tests/acceptance_watchdog.py --smoke`、`tests/acceptance_multi_agent.py`（三 Worker）通过。`tests/acceptance.py http://127.0.0.1:5184` 真实模型 READY 对话完成，1 条模型回执、0 条工具回执，chat span 为 ok。工具回执由受控用例验证。未逐项执行完整手工 casebook，未进入 Verify 或 Archive。

### Review 2 · Antigravity

2026-12-22T13:06:09+08:00 · `048023ee3c84`

- `I-01` · **fixed** · 主图、子图与评分器已接入原生 AgentOSChatOpenAI 与 scope_middleware，流式输出与回调正常
- `I-02` · **fixed** · with_structured_output 已透传 settings，400 tool_choice 降级重试在 route 与 plan_stages 验证通过
- `I-03` · **fixed** · AgentOSChatOpenAI.create 已透传四元组 httpx timeout
- `I-04` · **fixed** · PLUGIN_DEADLINE 已将剩余 RunBudget 传入 Adapter.call 与 plugins.call
- `I-05` · **fixed** · LoginRateLimiter 持锁预留进行中尝试并配合 shield 释放，支持 IPv6 /64 分桶
- `I-06` · **fixed** · Linux Worker 已执行 prctl(PR_SET_DUMPABLE, 0) 并设置插件目录 cwd，README 已说明边界
- `I-07` · **open** · 代码侧 system_tools 整组校验与搜索旧别名拦截已验证正确，但 3 个范围外测试文件共 7 个用例待迁移夹具
- `I-08` · **fixed** · API 已拆分整组与 capability_groups_partial，前端呈现半选并在扩大旧授权前确认
- `I-09` · **fixed** · 代理路径已统一封装进 _BoundedSearchTransport，512 KiB 上限与状态校验生效
- `I-10` · **fixed** · 已设置 terminate_on_close=False 并放行 GET/DELETE 405，会话握手通过
- `I-11` · **fixed** · 已显式设置 stream_chunk_timeout=None
- `I-12` · **fixed** · ModelTelemetryMiddleware 已捕获 BaseException，取消或异常时排空缓冲并写错误 span
- `I-13` · **fixed** · stream 降级前已排空实时缓冲，并改用单词边界正则避免误匹配 upstream
- `I-14` · **fixed** · plan_stages 与 Worker.execute 已对齐两种 fallback_reason 并兜底非预期异常
- `I-15` · **fixed** · Router 提示词阶段示例已修正为二维数组
- `I-16` · **fixed** · 能力降级尝试已记录带 request_id 的 model_attempt_failed，冷恢复不再重复计费
- `I-17` · **fixed** · 已删除死代码 json_reply 与 timed_completion，response_format 路由至非流式模型
- `I-18` · **fixed** · 已补齐真实图流式、非配额粘性回退、降级、延迟 MCP 校验与换租 superseded 审计断言
- `I-19` · **fixed** · mcp_oauth.py 全部 10 处发现阶段错误均统一返回 HTTP 502
- `I-20` · **fixed** · 离线安装已带 --no-deps --no-index 并在隔离 venv 内执行 pip check
- `I-21` · **fixed** · run_host 改为异步子进程并统一排队与执行超时，取消时终止进程组并回收槽位
- `I-22` · **fixed** · 三处写查重/预留路径均在事务提交 uncertain 后再抛出 tool_outcome_unknown
- `I-23` · **fixed** · ToolLifecycleMiddleware 已从延迟与即时 MCP 工具表恢复逻辑名、服务名与 framework=False
- `I-24` · **fixed** · 仅转换 ToolProblem 与 RecoverableToolError，普通 Problem 原样传播
- `I-25` · **fixed** · 关闭退出 DELETE 后超时清理不再突破截止时间，底层 transport 正常关闭
- `I-26` · **fixed** · README 已补充无 task 旧版本在多 Agent 线程失去 mention_agent 的升级说明
- `I-27` · **fixed** · 评分器提示与作用域 docstring 已移除旧 specialist 措辞
- `I-28` · **open** · 范围外 tests/watchdog_acceptance_controls.py 回放探针与 schema.sql 心跳默认值仍待 Verify 前清理
- `I-29` · **open** · OperationDiscovery 沿用 SkillsMiddleware 名称落入 model.scope_middleware 内层，破坏延迟披露 MCP 工具的回执、trace 与预算估算
- `I-30` · **open** · 非流式 _create_chat_result 未对齐 last_request_id 导致 stream_mode=messages 重复发出 AIMessage，且 build_graph 解包后漏提 model.budget
- `I-31` · **open** · web_search 可选背景 GET SSE 流正常 EOF 或非 405 状态码仍触发 _SearchAbort 中止成功搜索
- `I-32` · **open** · 插件子进程启动前的槽位排队超时被误标为 pending_tool_writes uncertain，不必要地阻断断点重试

# Review 2 · 跟进代码审查（code 模式）

**审查对象**：`refactor-native-deepagent-runtime`，分支 `refactor/native-deepagent-runtime`，对比基线 `0f343ea`，审查快照 `048023ee3c84`（Fix 1 提交后的工作区状态）。
**审查阶段与目标**：第 2 轮（follow-up）代码审查——逐项复核 Review 1 的 `I-01`～`I-28` 修复声明与回归测试，检查 Fix 1 改动是否引入新回归或遗漏规格要求，识别进入第 3 轮收口前必须解决的问题。

## 已执行检查与范围缺口

| 检查项 | 结果 |
| --- | --- |
| `uv run ruff check src/ tests/` | 通过（`All checks passed!`） |
| `uv run mypy --strict src/` | 通过（`Success: no issues found in 49 source files`） |
| `uv run pytest tests/ -q --cov=src/agentos` | **535 passed, 7 failed**（315.03s；7 个失败全部位于 `I-07` 记录的 3 个范围外旧夹具测试文件） |
| 前端静态资源哈希校验 | `index.html` 与 `workspace.js` 中全部 10 处 `?v=` 均与对应静态文件 SHA-256 前 12 位一致 |
| 定向只读探针复验 | 实测 `build_graph` 中间件装配顺序、8 个 MCP 工具延迟披露后的 `model_calls`/`model_request`/`chat` span、非流式降级下的 `graph.astream(stream_mode="messages")`、`web_search` 代理限流与可选 `GET` SSE EOF、Router `tool_choice` 400 降级、模型四元组 httpx 超时 |

**未执行 / 覆盖缺口**：
- 因 `I-07` 的 3 个范围外测试文件在 Agent 创建阶段即返回 HTTP 422，它们所覆盖的 MCP 资源分页与隔离、MCP 图像产物与导出、媒体策略版本复验尚未在当前快照下跑通。
- 本轮未在 Linux 宿主内核直接实测 `/proc/<ppid>/environ`（通过代码与 `ctypes` 调用参数审查核实 `PR_SET_DUMPABLE`），也未重跑多进程浏览器验收与真实外部模型验收。

## 总体判断

Fix 1 的整体质量很高：Review 1 提出的 **28 项问题中有 26 项已确认修复**（含 `I-01`～`I-06`、`I-08`～`I-27`），安全边界、写栅栏事务提交、登录并发预留、异步插件进程组回收、Router 结构化参数绑定及测试强度均达到预期。

当前仍需在第 3 轮前处理或确认收口的事项包括：
1. **1 个新增 P1 回归（`I-29`）**：Fix 1 将模型中间件接入 `create_deep_agent` 时，因 `OperationDiscovery` 仍覆写 `name = "SkillsMiddleware"`，被框架移至尾部并落入 `model.scope_middleware` **内层**，导致延迟披露 MCP 工具在已解锁调用时的 `model_calls` 回执、`model_request` 事件、`chat` span 输入增量与 `RunBudget` 估算失真。
2. **3 个新增 P2 边界问题（`I-30`、`I-31`、`I-32`）**：非流式降级路径缺少 `message.id` 对齐导致 `stream_mode="messages"` 重复输出 `AIMessage`（及直接调用 `build_graph(..., budget=None)` 漏取 `model.budget`）、`web_search` 可选背景 `GET` SSE 流正常 EOF 仍触发 `_SearchAbort`、插件槽位排队超时在未启动子进程时被误标为 `pending_tool_writes` `uncertain`。
3. **2 个受范围限制保持打开的既有项（`I-07`、`I-28`）**：`I-07` 代码侧校验已修复，仅剩 3 个范围外测试文件的旧夹具迁移受限于 `edit_paths`；`I-28` 的 2 个范围外文件同样维持延期说明，需在进入 Verify 前获准清理并使全量 `pytest` 变绿。

---

## 未关闭与新增问题（按严重度排序）

### I-29 · [P1 · 新增回归] `OperationDiscovery` 沿用 `"SkillsMiddleware"` 名称落入 `model.scope_middleware` 内层，破坏延迟披露 MCP 工具的回执、trace 与预算估算

- **位置**：[deep_graph.py#L220-L222](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L220-L222)、[deep_graph.py#L2630-L2642](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L2630-L2642)、[deep_graph.py#L2737-L2749](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L2737-L2749)，关联 [deep_model.py#L334-L347](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L334-L347) 与 [deep_model.py#L1840-L1895](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1840-L1895)
- **触发条件**：任一启用 `read_file` 且绑定了技能或 `>= 8` 个 MCP 工具（`LAZY_MCP_THRESHOLD = 8`）的作用域（`main` 或 `sub:general-purpose`），模型通过 `read_file` 读取 `/mcp-tools/.../SKILL.md` 解锁某个延迟 MCP 工具并在下一轮合法调用该工具。
- **影响**：
  1. `ModelTelemetryMiddleware` 在 `OperationDiscovery` 注入 `## Skills System` 提示词及追加已解锁 MCP 工具 schema **之前**就拍下了 `request.system_message` 与 `request.tools`。
  2. 模型合法调用已解锁的延迟 MCP 工具时，`parse_calls` 因 `name not in functions` 将 `model_calls.meta.requests[i]` 误标为 `"issue": "tool_not_disclosed"`，并丢弃脱敏后的 `"arguments"`。
  3. `run_events` 的 `model_request.tools` 始终为空（遗漏已披露的延迟 MCP 工具），`chat` span 的 `input_delta` 遗漏 `## Skills System` 系统提示段落，`RunBudget.reserve` 与 `media_context_limit` 漏算整个技能目录和已披露工具 schema 的输入 token。
- **证据**：对 `build_graph`（配置 8～9 个 MCP 工具）执行探针实测，`create_agent` 最终中间件顺序为 `11: _ScopeToolFilterMiddleware -> 12: ModelTelemetryMiddleware -> 13: ModelResilienceMiddleware -> 14: ModelRetryMiddleware -> 15: MediaHydrationMiddleware -> 16: SkillsMiddleware(OperationDiscovery)`。第 1 轮读取 `SKILL.md` 解锁 `mcp:srv1:op_0` 后，第 2 轮合法调用该工具时记录到 `requests=[{'name': 'mcp:srv1:op_0', 'id': 'call_mcp0', 'issue': 'tool_not_disclosed'}]`（缺失 `'arguments'`）、`model_request.tools=[]` 且 `chat` span 不含 `'Skills System'`。原因是 `deepagents.graph.create_deep_agent` 会把 `name == "SkillsMiddleware"` 的中间件固定放到尾部，而把其余自定义中间件插在 `_main_core_names` 之后、尾部之前。
- **修正方向**：
  1. 移除 `OperationDiscovery` 上的 `@property def name -> "SkillsMiddleware"`（使其使用独立名称 `"OperationDiscovery"`，不再被 `create_deep_agent` 抽到尾部；`build_graph` 已显式构造 `general-purpose` 子图，不依赖默认 GP 的自动 `skills` 继承）。
  2. 在 `build_scope_middleware` 中将顺序调整为 `_ScopeToolFilterMiddleware` -> `OperationDiscovery` -> `cfg.model.scope_middleware`（注意 `_ScopeToolFilterMiddleware` 必须保持在 `OperationDiscovery` 外层，因为 `_skill_tools_disclosed` 通过 `ExtendedModelResponse.command` 在本轮模型返回后才写入 state，若反转会在披露当轮误过滤；确保 `AgentOSRubricMiddleware` 等不依赖尾部位置的中间件顺序不受影响）。
- **回归检查**：在测试中构造 8 个 MCP 工具 + `MeteredChatModel` 的图，第 1 轮 `read_file` 解锁其中一个工具、第 2 轮调用该工具，断言第 2 轮 `model_calls` 的 `requests` 含脱敏 `arguments` 且**无** `"issue": "tool_not_disclosed"`，`model_request` 事件的 `tools` 含该工具，`chat` span 的 `input_delta` 含 `"## Skills System"`。

### I-07 · [P1 · 代码已修复，范围外测试夹具阻塞] `legacy system_tools` 校验已生效，但 3 个范围外测试文件共 7 个用例待迁移夹具

- **位置**：已修复代码位于 [store.py#L2525-L2543](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/store.py#L2525-L2543)、[store.py#L2559-L2565](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/store.py#L2559-L2565)、[api.py#L431-L444](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/api.py#L431-L444)；受阻测试位于范围外文件 [test_mcp_resources_and_images.py#L179](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_mcp_resources_and_images.py#L179)（及 L237、L727）、[test_media_policy.py#L48](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_media_policy.py#L48)、[test_web_fetch_and_evidence.py#L413](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_web_fetch_and_evidence.py#L413)
- **触发条件**：运行全量 `uv run pytest tests/`。
- **影响**：生产代码已严格满足规格（显式非空 `system_tools` 必须精确匹配合法能力组展开，缺读取依赖返回 422 `files_read_required`，零散子集或未授权 `builtin:web_search` 旧别名返回 422 `invalid_tool` 且不创建版本，历史已落库版本仍按原快照运行）。但上述 3 个不在本轮 `edit_paths` 内的测试文件仍用零散 `system_tools` 创建测试 Agent，导致全量套件有 7 个用例在 setup 阶段失败，按照 `AGENTS.md` 不能在红灯状态下进入 Verify。
- **证据**：本轮实跑全量 `pytest` 得到 `7 failed, 535 passed`，失败列表与 Fix 1 交接表完全一致；范围外文件 `git status` 干净，未发生越界修改。
- **修正方向**：维持 Fix 1 的 `store.py`/`api.py` 校验代码不变（切勿回退以免重新违反规格）。由于这 3 个测试文件不在当前周期的 `edit_paths` 内，Fix 阶段可继续标记 `blocked`，并在周期结束后、进入 OpenSpec Verify 前获用户授权将测试夹具迁移至 `capability_groups`（需模拟预升级细粒度快照的用例直接写库种子）后重跑全量测试。
- **回归检查**：夹具迁移后重跑这 7 个用例与全量 `pytest`，确认 0 failed 且 `test_general_tools_catalog.py:725-756` 继续通过。

### I-30 · [P2 · 新增] 非流式 `_create_chat_result` 未对齐 `last_request_id` 导致 `stream_mode="messages"` 重复发出 `AIMessage`，且 `build_graph` 解包 `native_model` 后漏提 `model.budget`

- **位置**：[deep_model.py#L1064-L1075](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1064-L1075) 与 [deep_graph.py#L2765](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L2765)、[deep_graph.py#L2853-L2858](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L2853-L2858)
- **触发条件**：
  1. 发生 `400 "stream not supported"` 降级或 `response_format` 走 `non_streaming_llm` 时，调用方消费 `graph.astream(..., stream_mode="messages")`。
  2. 调用方或测试直接调用 `build_graph(metered_model, ...)` 而未显式传 `budget=metered_model.budget`。
- **影响**：
  1. 流式路径在 `_convert_chunk_to_generation_chunk`（L992-994）把 chunk ID 设为 `turn.last_request_id`，与 `ModelTelemetryMiddleware` 最终写回的 `AIMessage.id` 一致，因此 LangGraph `StreamMessagesHandler` 能正常去重；但非流式 `_create_chat_result` 保留了 `lc_run--...` ID，随后 `ModelTelemetryMiddleware`（L2110）将其改写为 `request_id`，导致 `stream_mode="messages"` 对同一轮回复发出两条不同 ID 的完整 `AIMessage`。
  2. `build_graph` 将 `model.native_model` 传给 `create_deep_agent` 后，`BudgetNoticeMiddleware`（`deep_graph.py:1006`）上的 `getattr(request.model, "budget", None)` 兜底失效（不同于 `build_graph` 在 L2853-2858 已自动提取的 `model.store` / `model.run`）。
- **证据**：探针在 `400 "stream not supported"` 降级后运行 `graph.astream(stream_mode="messages")`，实测收到 `[('AIMessage', 'lc_run--...', 'Non-stream reply'), ('AIMessage', '<request_id>', 'Non-stream reply')]`；检查 `hasattr(AgentOSChatOpenAI, "budget")` 为 `False`。
- **修正方向**：
  1. 在 `AgentOSChatOpenAI._create_chat_result` 中，若 `(turn := _TURN_STATE_CTX.get()) is not None and turn.last_request_id`，将 `gen.message.id = turn.last_request_id`。
  2. 在 `build_graph` 入口像提取 `main_store`/`main_run` 一样解析 `eff_budget = budget if budget is not None else (model.budget if isinstance(model, MeteredChatModel) else None)` 并向下传递。
- **回归检查**：模拟一次 `stream` 400 降级后运行 `graph.astream(..., stream_mode="messages")`，断言仅收到一条最终 `AIMessage` 且 ID 与 checkpoint 一致；不传 `budget` 调用 `build_graph(metered_model, ...)` 时断言请求末尾包含 `[Remaining budget:`。

### I-31 · [P2 · 新增] `web_search` 可选背景 `GET` SSE 流正常 EOF 或非 405 状态码仍触发 `_SearchAbort` 导致成功搜索被中止

- **位置**：[web_search.py#L81-L82](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L81-L82)、[web_search.py#L101-L104](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L101-L104)、[web_search.py#L127-L134](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L127-L134)
- **触发条件**：`mcp.exa.ai` 在 `initialize` 返回 `mcp-session-id` 后，对 MCP SDK 自动发起的可选背景 `GET` 流（`handle_get_stream`）返回 `200 text/event-stream` 并在 `POST tools/call` 完成前正常关闭流（EOF），或网关/服务端对该可选 `GET` 返回 `404`/`501` 等非 `405` 状态码。
- **影响**：`_BoundedAsyncByteStream` 对 `GET` 同样设置了 `is_sse=True`，在流正常 EOF 时抛出 `_SearchAbort(BaseException)`，直接穿透 SDK `handle_get_stream` 的 `except Exception:` 并炸毁整个 `TaskGroup`，导致 `POST tools/call` 明明成功却返回 `Problem(502, "search_unavailable")`；并发 `GET` 还会覆盖共享的 `self.last_response_sse`。
- **证据**：Mock 探针实测 `initialize` 带 `mcp-session-id`、`GET` 返回 `200 text/event-stream`（`b": connected\n\n"` 后正常 EOF）、`POST tools/call` 50ms 后返回合法 JSON 时，`web_search.search` 以 `Problem(502, "search_unavailable")` 失败。
- **修正方向**：对 `_BoundedAsyncByteStream` 仅在 `is_sse and request.method == "POST"` 时启用 `is_sse` 的半截 EOF 中止（保留 `GET` 流上的 512 KiB 字节上限保护），仅在 `request.method == "POST"` 时更新 `self.last_response_sse`，并对 `mcp.exa.ai` 可选 `GET` 的非 2xx 响应（429 除外）关闭原流后返回普通状态响应交由 SDK 处理。
- **回归检查**：在 `tests/test_web_search.py` 的 `mcp-session-id` 握手测试中增加 `GET` 返回 `200 text/event-stream` 立即 EOF（而 `POST tools/call` 延迟返回结果）及 `GET 404` 的参数化用例，断言搜索正常返回结果。

### I-32 · [P2 · 新增] 插件子进程启动前的槽位排队超时被误标为 `pending_tool_writes` `uncertain`，不必要地阻断断点重试

- **位置**：[worker_plugins.py#L80-L86](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L80-L86)、[worker_plugins.py#L105-L106](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L105-L106) 与 [deep_execution.py#L1097-L1104](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_execution.py#L1097-L1104)、[deep_execution.py#L1166-L1208](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_execution.py#L1166-L1208)
- **触发条件**：Worker 的 4 个 `_HOST_SLOTS` 全部繁忙，第 5 个插件工具调用在 `while not _HOST_SLOTS.acquire(blocking=False)` 排队阶段超时（或进入 `run_host` 时 `limit <= 0`），**尚未执行** `asyncio.create_subprocess_exec`。
- **影响**：`deep_execution.py:1097` 在调用插件前已写入 `pending_tool_writes`（所有 wheel 工具 `read_only=False`）。由于未启动子进程时的超时与执行中超时抛出相同的 `ValueError("Plugin call timed out")`，`deep_execution.py` 将其视为结果未知（`definite = False`），把记录升为 `uncertain` 并报 `tool_outcome_unknown`，导致用户无法执行 `POST /api/tasks/{task}/rerun`（返回 `409 rerun_write_outcome_unknown`），尽管插件代码从未运行。
- **证据**：`worker_plugins.py:80-86` 在获取槽位前超时即进入 `except TimeoutError` 抛出 `ValueError("Plugin call timed out")`，`deep_execution.py:1166-1199` 对普通 `ValueError` 执行 `mark_uncertain`。
- **修正方向**：区分 `create_subprocess_exec` 之前的排队/预算耗尽超时与子进程启动后的执行超时（例如启动前超时抛出带明确确定性标识的异常或在 `budget.deadline` 到期时转抛 `BusinessToolError("run_deadline")`，使 `deep_execution.py` 走 `release_write` 释放预留而非 `mark_uncertain`）。
- **回归检查**：占满 `_HOST_SLOTS` 后以短超时触发第二个插件调用失败，断言该任务的 `pending_tool_writes` 无 `uncertain`/`pending` 残留且允许从断点 `rerun`。

### I-28 · [P2 · 范围外延期项] `watchdog_acceptance_controls.py` 退役回放探针与 `schema.sql` 心跳默认值残留

- **位置**：范围外文件 `tests/watchdog_acceptance_controls.py:1265,1409` 与 `src/agentos/schema.sql:856,860`
- **触发条件**：审计退役 `/watchdog-replay` 引用与新建数据库表默认列定义。
- **影响**：运行时 Worker upsert 始终显式写入 `watchdog_mode`，故不影响线上逻辑，但表结构默认值仍为 `'observe'` 且旧测试辅助脚本残留 404 探针。
- **证据**：两个文件均不在本轮 `edit_paths` 中，Fix 1 将其标记为 `deferred` 符合范围约束。
- **修正方向**：Fix 阶段继续维持 `deferred`，在进入 OpenSpec Verify 前与 `I-07` 的范围外测试夹具一并清理并验证新库/升级库一致性。
- **回归检查**：清理后确认全仓无 `/watchdog-replay` 调用探针，且 `worker_heartbeats.watchdog_mode` 默认值与代码一致。

---

## Review 1 已确认关闭项（26 项 `fixed`）

| ID | 复核证据摘要 |
| --- | --- |
| `I-01` | 主图、`general-purpose` 与评分器均改传 `native_model` 与 `scope_middleware`（[deep_graph.py#L2708-L2723](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L2708-L2723)、[#L3032](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L3032)、[#L3051](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L3051)），流式图输出与回调实测收到完整增量且无重复，`bind_tools` 保留 `mcp_usage`（衍生顺序与非流式细节单列为 `I-29`、`I-30`）。 |
| `I-02` | `_run_model_middleware_pipeline` 将 `**settings` 传入 `with_structured_output`（[deep_model.py#L2388-L2398](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L2388-L2398)），400 降级重试成功剥离 `tool_choice` 并完成路由。 |
| `I-03` | `AgentOSChatOpenAI.create` 传入四元组 `timeout`（[deep_model.py#L787](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L787)），探针确认流式与非流式均为 `connect=12, read/write/pool=150`。 |
| `I-04` | `PLUGIN_DEADLINE` 贯穿 `make_business_call` → `Adapter.call` → `WorkerPlugins.call`（[deep_execution.py#L1033-L1036](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_execution.py#L1033-L1036)、[runtime.py#L114-L119](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/runtime.py#L114-L119)）。 |
| `I-05` | `LoginRateLimiter.check(reserve=True)` 持锁预留进行中槽位并配合 `asyncio.shield` 确保释放（[store.py#L276-L303](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/store.py#L276-L303)、[api.py#L349-L368](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/api.py#L349-L368)），支持 IPv6 `/64` 分桶。 |
| `I-06` | `protect_worker_environment()` 在 Linux Worker 上执行 `prctl(PR_SET_DUMPABLE, 0)`（[worker_plugins.py#L40-L48](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L40-L48)），不影响 `/proc/<pid>/stat` 健康检查，`README.md` 已载明可信 wheel 边界。 |
| `I-08` | `partial_capability_groups` 准确区分整组与部分授权（[general_tools.py#L415-L431](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/general_tools.py#L415-L431)），UI 半选状态、确认弹窗与中英文文案均已就位。 |
| `I-09` | 代理与直连统一经 `_BoundedSearchTransport` 封装，`client._mounts` 为空，代理下 512 KiB 上限与状态校验实测生效（[web_search.py#L149-L165](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L149-L165)）。 |
| `I-10` | `terminate_on_close=False` 配合 `GET`/`DELETE` 405 放行（[web_search.py#L101-L104](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L101-L104)、[#L203](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L203)），JSON 与 SSE 会话握手均通过。 |
| `I-11` | `stream_chunk_timeout=None` 已显式配置（[deep_model.py#L788](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L788)）。 |
| `I-12` | `ModelTelemetryMiddleware` 捕获 `BaseException`，取消与非预期异常均排空实时缓冲并写错误 span（[deep_model.py#L2035-L2055](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L2035-L2055)）。 |
| `I-13` | 降级前执行 `abort_and_drain`，流参数匹配收紧为 `\bstream(?:ing|_options)?\b`（[deep_model.py#L1225](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1225)、[#L1462-L1465](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1462-L1465)）。 |
| `I-14` | `invalid_stage_plan_fallback` 与 `parallel_error_fallback` 已对齐 `design.md` 并覆盖非预期异常（[runtime.py#L271-L276](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/runtime.py#L271-L276)、[#L591-L602](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/runtime.py#L591-L602)）。 |
| `I-15` | Router 提示词阶段示例已修正为二维数组（[runtime.py#L298-L305](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/runtime.py#L298-L305)）。 |
| `I-16` | 能力降级写入带 `request_id` 的 `model_attempt_failed`（[deep_model.py#L1446-L1461](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1446-L1461)），`RunBudget.from_run` 冷恢复不再重复扣费。 |
| `I-17` | 已删除死代码 `json_reply`/`timed_completion`，`response_format` 走 `non_streaming_llm`（[deep_model.py#L1435-L1439](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1435-L1439)）。 |
| `I-18` | `test_metering.py` 与 `test_context_tools.py` 已替换为端到端图流式、非配额连接失败粘性回退、降级与 superseded 审计断言。 |
| `I-19` | `mcp_oauth.py` 全部 10 处发现阶段错误均统一返回 HTTP 502。 |
| `I-20` | 离线安装显式带 `--no-deps --no-index` 并追加隔离 `pip check` 拦截缺失依赖（[worker_plugins.py#L139-L165](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L139-L165)）。 |
| `I-21` | `run_host` 改用 `asyncio.create_subprocess_exec`，统一排队与执行超时，取消时 `killpg` 并 `wait` 回收（[worker_plugins.py#L70-L112](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L70-L112)）。 |
| `I-22` | 三处写查重/预留路径均在事务提交 `uncertain` 后再抛出 `BusinessToolError("tool_outcome_unknown")`（[pending_writes.py#L159-L300](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/pending_writes.py#L159-L300)）。 |
| `I-23` | `ToolLifecycleMiddleware` 从延迟与即时 MCP 工具表恢复逻辑名、`server_name`、`remote_name` 与 `framework=False`（[deep_graph.py#L394-L435](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L394-L435)）。 |
| `I-24` | 仅转换 `ToolProblem` 与 `RecoverableToolError`，普通 `Problem` 原样传播，`superseded` 转 `FatalRunError`（[deep_graph.py#L357-L379](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L357-L379)）。 |
| `I-25` | `terminate_on_close=False` 消除了退出 `DELETE` 超时拖延，超时探针在截止时间附近准时返回且底层 transport 正常关闭。 |
| `I-26` | `README.md` 第 47 行已补充无 `task` 旧版本在多 Agent 线程中无法使用 `mention_agent` 的说明与迁移指引。 |
| `I-27` | `_GRADER_FS_HINT` 与两处作用域 docstring 已改为 `general-purpose` 表述（[deep_graph.py#L120-L127](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L120-L127)）。 |

## 第 3 轮收口审查重点

1. 核验 `I-29`（P1）中间件顺序修复后，延迟披露 MCP 工具与技能提示词在 `model_calls`、`model_request`、`chat` span 和 `RunBudget` 中的准确性，以及与 `_ScopeToolFilterMiddleware`、`SummarizationMiddleware`、`AgentOSRubricMiddleware` 的组合无回归。
2. 核验 `I-30`、`I-31`、`I-32` 三项 P2 修复及对应回归测试。
3. 根据 `I-07` 与 `I-28` 当时的范围授权进展，在 Review 3 给出明确的准入结论（`pass` / `conditional` / `block`）。

### Fix 2 · Codex

2026-12-22T13:18:02+08:00 · `e99d1bfe6999`

- `I-07` · **blocked** · 按用户决定保持严格授权校验，3 份范围外测试未改动。7 个用例仍因旧版 system_tools 夹具失败，需另行迁移后再验。
- `I-28` · **deferred** · 退役回放探针和心跳列默认值在范围外，待 Verify 前另行清理，并对比新建和升级数据库。
- `I-29` · **fixed** · 在作用域过滤后、模型计量前注入技能提示和已解锁的工具。主图和 general-purpose 子图均核对了回执、追踪和预算。
- `I-30` · **fixed** · 非流式回复复用本次请求 ID，未显式指定预算时继承计量模型预算。降级只发一条回复，ID 与检查点一致。
- `I-31` · **fixed** · 可选 GET 结束或不受支持时交给 SDK 处理。保留 429、字节上限和 POST 截断保护，JSON 与 SSE 测试通过。
- `I-32` · **fixed** · 插件启动前超时释放写入预留，重试接口返回 200。启动后超时仍保留 uncertain 并禁止重试。

**第 2 轮代码修复**　分支 `refactor/native-deepagent-runtime`，基线 `0f343eab03bbdba2d15141fd7a563df8c970a87d`。可交由 Antigravity 进行 Review 3。4 个新增问题已修复，I-07 仍阻塞 Verify，I-28 延期。未修改 OpenSpec 计划和验收条件。

#### 触发条件与复验

修复前先运行 `uv run pytest -q tests/test_metering.py tests/test_worker_plugins.py tests/test_web_search.py -k 'disclosed_mcp or graph_ or plugin_timeout_rerun or session_handshake' --tb=short`，11 项失败、5 项通过。生成验证快照后相同命令 16 项全部通过。

| 编号 | 修复前的表现 | 本轮验证结果 |
| --- | --- | --- |
| I-29 | 8 个 MCP 工具中经 read_file 解锁的工具已执行，但记录为 tool_not_disclosed | `OperationDiscovery` 使用独立名称，位于作用域过滤和模型计量之间。第 2 次请求包含目标工具和脱敏参数，首个 chat 的 input_delta 含 Skills System，计入提示和工具定义。独立子图探针的 5 次请求中，仅子图披露后两次可见该工具，执行 1 次，父图权限不变。 |
| I-30 | 流式请求返回 400 后同一内容出现两个 ID，省略 budget 时末条消息缺少预算 | 依次尝试流式和非流式，messages 仅输出一条最终答复，ID 与检查点相同。直接构造图时可见 Remaining budget 提示，原有流式增量和计量断言仍通过。 |
| I-31 | 可选 GET 提前 EOF、404 或 501 均使搜索失败 | 使用带会话 ID 的真实 SDK 握手和受控传输，覆盖 GET 200 提前 EOF、405、404、501 与 429，POST 分别返回 SSE 和 JSON。独立传输探针复核 GET 不覆盖 POST 状态、超过 512 KiB 中止、POST 截断和其他主机出错仍会失败。 |
| I-32 | 插件进入时已超时、或等待槽位超时均留下 uncertain | 两种启动前超时均无预留残留，独立探针经 POST /api/tasks/{task}/rerun 返回 200，原会话完成，模拟插件执行一次。子进程已启动后超时仍写入 uncertain 并阻止重试。 |

#### 验证结果与范围限制

- `uv sync --locked`、`uv run ruff check src/ tests/`、`uv run mypy --strict src/`（49 个源文件）、`uv build`、`openspec validate refactor-native-deepagent-runtime --strict` 和 `git diff --check` 通过。
- `uv run pytest -q tests/test_metering.py tests/test_web_search.py tests/test_worker_plugins.py tests/test_checkpoint_rerun.py tests/test_general_tools_catalog.py tests/test_deep_runtime.py tests/test_skills.py tests/test_mcp_connections.py::test_lazy_mcp_survives_pre_summarization_tool_call_id_collision_and_compaction --tb=short` 通过 112 项。
- `uv run python tests/acceptance_general_tools.py verify` 和 `uv run python tests/acceptance_mcp_skills.py` 通过。本地模拟模型与 MCP 服务在新 Worker 上恢复原会话，完成 2 次技能文件读取和 1 次授权 MCP 调用。
- 真实模型验收首次就绪探测失败，改为直连本机健康端点，在全新的 `agentos_test` 临时 schema 启动 API 与 Worker，`uv run python tests/acceptance.py http://127.0.0.1:5184` 通过。数据库实查 1 次模型调用，输入 5469、输出 3 tokens，工具调用 0 次，符合 READY 用例。
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` 完成 556 项，549 通过、7 失败、覆盖率 85%，另有 1 条 Pydantic 字段别名警告。与 Fix 1 相比多通过 14 项，失败名单不变。以下为本轮原始失败用例。

- `tests/test_mcp_resources_and_images.py::test_mcp_resource_discovery_identity_generations_and_thread_banner`
- `tests/test_mcp_resources_and_images.py::test_mcp_resource_runtime_pagination_templates_consent_isolation_and_stale_identity`
- `tests/test_mcp_resources_and_images.py::test_mcp_image_output_delivery_export_invalid_terminal_replay_and_drop_uncertainty`
- `tests/test_media_policy.py::test_staging_submission_and_router`
- `tests/test_media_policy.py::test_assignment_rechecks_selected_revision`
- `tests/test_media_policy.py::test_pending_media_cannot_restore_removed_candidate`
- `tests/test_web_fetch_and_evidence.py::test_offline_current_time_and_independent_fetch_search_selection`

I-07 按用户决定不扩大范围。上述 7 项仍使用零散的 `system_tools` 创建 Agent，被拒绝后表现为 422、缺少 id 或 invalid_tool，未跑通对应后续业务断言。整组授权、依赖和旧快照回归通过。进入 Verify 前需在另行授权的范围内迁移测试，独立细粒度授权场景使用升级前的版本快照，并重跑这 7 项和全量测试。

I-28 已复核 `tests/watchdog_acceptance_controls.py` 第 1265、1409 行仍调用退役回放端点，`src/agentos/schema.sql` 第 856、860 行仍以 observe 为默认值。进入 Verify 前另行移除旧探针并验证新建和升级库的心跳默认值为 enforce。用 `git diff --exit-code` 对比基线，上述 5 个范围外文件均无改动。

### Review 3 · Antigravity · 阻断 (block)

2026-12-22T13:23:10+08:00 · `e99d1bfe6999`

- `I-07` · **open** · 生产代码整组校验已验证正确，但 3 个范围外测试文件共 7 个旧夹具用例失败，仍阻塞进入 Verify
- `I-28` · **open** · 范围外 watchdog_acceptance_controls.py 退役回放探针与 schema.sql 心跳默认值仍待进入 Verify 前清理
- `I-29` · **fixed** · OperationDiscovery 已使用独立名称并置于 _ScopeToolFilter 与模型计量之间，披露回执、trace 与预算校验通过
- `I-30` · **fixed** · _create_chat_result 已对齐 last_request_id 消除非流式重复消息，build_graph 已自动继承 model.budget
- `I-31` · **fixed** · web_search 仅对 POST SSE 启用提前 EOF 中止并将可选 GET 非 2xx 交由 SDK 处理，握手回归通过
- `I-32` · **fixed** · 插件启动前排队或预算到期抛出 PluginQueueTimeout 并释放写预留，断点 rerun 恢复可用

**审查阶段与准入结论（阻断 / `block`）**：本轮评估 `refactor-native-deepagent-runtime` 从实现（Apply）进入 **OpenSpec Verify** 的就绪度。当前审查范围（`edit_paths` 共 72 个文件）内的**全部生产实现与范围内测试代码均已验证正确**（累计 32 项问题中 **30 项已确认关闭**，`I-07` 的生产代码校验亦已验证正确，本轮 **0 项新增问题**）；但由于 3 个不在本轮 `edit_paths` 内的测试文件（`I-07`）仍使用旧版零散 `system_tools` 夹具导致全量 `uv run pytest tests/` 存在 **7 项 setup 失败**，在完成范围外夹具迁移并使全量测试通过前，**暂不能直接进入 OpenSpec Verify**。在当前三轮周期收尾后，可立即在独立授权范围内执行下述最小夹具迁移与范围外清理，随后进入 Verify。

## 基线、范围、已执行检查与未覆盖项

- **分支与基线**：分支 `refactor/native-deepagent-runtime`，对比基线 `0f343ea`，审查快照 `e99d1bfe6999`（Fix 2 提交状态）。
- **已执行检查**：
  - `uv run ruff check src/ tests/`：通过（0 错误）。
  - `uv run mypy --strict src/`：通过（49 个源文件 0 问题）。
  - 定向回归测试套件（112 项）：`uv run pytest -q tests/test_metering.py tests/test_web_search.py tests/test_worker_plugins.py tests/test_checkpoint_rerun.py tests/test_general_tools_catalog.py tests/test_deep_runtime.py tests/test_skills.py tests/test_mcp_connections.py::test_lazy_mcp_survives_pre_summarization_tool_call_id_collision_and_compaction` **112 passed**（52.53s）。
  - 中间件装配探针实测：`build_graph`（9 个延迟 MCP 工具）在 `create_agent` 中的最终顺序已确认为 `_ScopeToolFilterMiddleware (11) -> OperationDiscovery (12) -> ModelTelemetryMiddleware (13) -> ModelResilienceMiddleware (14) -> ModelRetryMiddleware (15) -> MediaHydrationMiddleware (16)`，且 `OperationDiscovery` 保留 `SkillsState` 私有状态隔离。
- **未测试 / 待后续阶段覆盖项**：
  - 受 `I-07` setup 422 拦截的 7 个范围外用例后续业务断言（MCP 资源发现/分页/凭据隔离、MCP 图像输出与导出、媒体策略版本复验）尚未在全量套件中跑通。
  - 完整手工验收用例集（`openspec/changes/refactor-native-deepagent-runtime/testcases.md` ND-01～ND-10）属于后续 Verify 阶段工作；macOS 宿主未直接做 Linux 内核 `/proc/<ppid>/environ` 实机读取（已由 Fix 阶段的 Linux 虚拟机探针与单元测试覆盖）。

---

## 历史问题对账（`I-01`～`I-32`）

### 1. 本轮确认关闭项（4 项 `fixed`，累计关闭 30 项）

- **`I-29`（`fixed`）**：[deep_graph.py#L205-L219](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L205-L219) 已移除 `OperationDiscovery` 上的 `"SkillsMiddleware"` 名称覆写，并在 [deep_graph.py#L2722-L2744](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L2722-L2744) 将 `OperationDiscovery` 置于 `_ScopeToolFilterMiddleware` 之后、`cfg.model.scope_middleware` 之前。探针与 [test_metering.py#L225-L303](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_metering.py#L225-L303) 验证第 2 轮调用已解锁延迟 MCP 工具时，`model_calls` 记录脱敏 `arguments` 且无 `"tool_not_disclosed"` 误标，`model_request.tools` 包含已解锁工具，首个 `chat` span `input_delta` 包含 `"## Skills System"`，预算估算覆盖完整提示词与工具 schema。
- **`I-30`（`fixed`）**：[deep_model.py#L1066-L1067](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_model.py#L1066-L1067) 在 `_create_chat_result` 中将非流式 `AIMessage.id` 对齐为 `turn.last_request_id`；[deep_graph.py#L2785-L2786](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_graph.py#L2785-L2786) 在 `budget is None` 时自动继承 `model.budget`。[test_metering.py#L216](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_metering.py#L216) 与 [test_metering.py#L305-L336](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_metering.py#L305-L336) 验证流式 400 降级后 `stream_mode="messages"` 仅输出单条与 checkpoint ID 一致的 `AIMessage`，且省略 `budget` 时仍注入 `[Remaining budget:`。
- **`I-31`（`fixed`）**：[web_search.py#L81](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L81)、[#L111-L115](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L111-L115)、[#L129-L137](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/web_search.py#L129-L137) 仅对 `POST` SSE 启用提前 EOF 中止与 `last_response_sse` 更新，并将 `mcp.exa.ai` 可选 `GET` 的非 2xx（429 除外）关闭流后交由 SDK 处理，同时保留 512 KiB 流式上限。[test_web_search.py#L665-L721](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_web_search.py#L665-L721) 参数化验证 `GET` `200`（提前 EOF）、`405`、`404`、`501`、`429` × JSON/SSE 均符合预期。
- **`I-32`（`fixed`）**：[worker_plugins.py#L78-L114](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/worker_plugins.py#L78-L114) 对未获取槽位或入口已到期的超时抛出 `PluginQueueTimeout`，[deep_execution.py#L1166-L1168](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/deep_execution.py#L1166-L1168) 将其识别为确定性未执行并调用 `release_write` 释放预留，而子进程已启动后的超时仍标为 `uncertain`。[test_worker_plugins.py#L562-L609](file:///Users/tiny-mini/coding/ai-projects/AgentOS/tests/test_worker_plugins.py#L562-L609) 覆盖 `expired`、`queued`、`running` 三种阶段并验证断点 `rerun` 行为。
- **第 1～2 轮已关闭项（26 项维持 `fixed`）**：`I-01`～`I-06`、`I-08`～`I-27` 在本轮定向检查中无回归。

### 2. 剩余准入阻断项（1 项：`I-07`）与新增阻断项（0 项）

- **既有阻断项 `I-07`（`open`，P1）**：
  - **现状证据**：生产侧校验代码（[store.py#L2525-L2565](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/store.py#L2525-L2565)、[api.py#L431-L444](file:///Users/tiny-mini/coding/ai-projects/AgentOS/src/agentos/api.py#L431-L444)）已完整实现能力组契约并经 `test_general_tools_catalog.py` 验证；但范围外的 `tests/test_mcp_resources_and_images.py`（3 项）、`tests/test_media_policy.py`（3 项）、`tests/test_web_fetch_and_evidence.py`（1 项）因不在本周期 `edit_paths` 内未被修改，全量 `pytest` 仍为 `549 passed, 7 failed`，按 `AGENTS.md` 阻断进入 Verify。
  - **解除阻断的最小修改**：在周期锁释放后，将 `tests/test_mcp_resources_and_images.py`（L179、L237、L727）与 `tests/test_media_policy.py`（L48）中的测试 Agent 定义改为合法 `capability_groups`（如 `["files_read"]` 或 `["files_read", "files_write"]`）；将 `tests/test_web_fetch_and_evidence.py`（L413）中专门验证预升级独立细粒度快照的用例改为直接写库种子版本。
  - **解除阻断的验证检查**：运行 `uv run pytest tests/test_mcp_resources_and_images.py tests/test_media_policy.py tests/test_web_fetch_and_evidence.py` 与全量 `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`，确认 **0 failed** 且覆盖率 `>= 80%`。
- **本轮新增阻断项**：无（0 项）。

### 3. 非阻断的范围外延期清理项（不计入阻断数：`I-28`）

- **`I-28`（`open`，P2 范围外清理）**：`tests/watchdog_acceptance_controls.py`（L1265、L1409）的退役 `/watchdog-replay` 探针与 `src/agentos/schema.sql`（L856、L860）的 `worker_heartbeats.watchdog_mode DEFAULT 'observe'` 不在 `edit_paths` 内且不影响当前 Worker 运行时行为。建议在进入 OpenSpec Verify 前与 `I-07` 测试夹具一并清理，并验证新库/升级库列默认值一致。

### Fix 3 · Codex · 阻断 (block)

2026-12-22T13:25:42+08:00 · `e99d1bfe6999`

- `I-07` · **blocked** · 用户要求保留范围边界。三份旧夹具复跑仍有相同 7 项失败，阻断进入 Verify。需独立迁移夹具并通过专项及全量回归。
- `I-28` · **deferred** · 两处退役探针和心跳列默认值在交接范围外。Worker 显式写入 enforce，计划在 Verify 前独立清理并验证新建与升级库。

**第 3 轮代码修复结论为阻断（block）。** 当前不能从 Apply 进入 OpenSpec Verify。32 项中已确认关闭 30 项。I-07 是唯一阻断项，I-28 延期。没有新增问题。分支 `refactor/native-deepagent-runtime`，基线 `0f343eab03bbdba2d15141fd7a563df8c970a87d`。验证快照与 Fix 2、Review 3 一致。本轮未改实现、测试或计划。五个涉及的文件均未列入 72 个可编辑路径，`git diff --exit-code` 确认与基线一致。

#### I-07 · 授权检查通过，7 个旧夹具仍阻塞验证

- 本轮实跑 `uv run pytest -q tests/test_mcp_resources_and_images.py tests/test_media_policy.py tests/test_web_fetch_and_evidence.py --tb=short`，13 通过、7 失败。逐项对比失败用例 ID，与上文 Fix 2 列表完全一致。MCP 资源和图像 3 项、媒体策略 3 项、网页抓取 1 项。旧版零散 system_tools 授权在创建 Agent 时被拒绝，出现 422、缺少返回 id 或 invalid_tool，后续业务断言尚未通过验证。
- 本轮实跑 `uv run pytest -q tests/test_general_tools_catalog.py tests/test_watchdog.py::test_worker_mode_parsing_and_single_mode_watchdog_surface --tb=short`，7 项全部通过。保持生产代码整组校验、读取依赖和历史版本保护。相同快照沿用 Fix 2 的全量运行结果，549 通过、7 失败、1 条警告、覆盖率 85%。本轮未重复执行全量或手工验收。严格 OpenSpec 校验和 `git diff --check` 通过。
- 解除阻断需另行授权迁移前三份文件里的旧夹具。新建 Agent 采用合法 capability_groups，独立授权的历史场景使用预升级版本快照，保留原有隔离及禁止搜索断言。复跑上述三份测试与 `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`，确认零失败且覆盖率至少 80%。

#### I-28 · 进入 Verify 前另行清理

- `tests/watchdog_acceptance_controls.py` 的第 1265、1409 行仍调用退役的 watchdog-replay。核对 `src/agentos/schema.sql` 第 856、860 行，并在 agentos_test 中分别创建全新 schema、缺少 watchdog_mode 列的旧表、已有 observe 默认值的旧表。每种场景执行 Store.initialize 后，省略该列直接插入均得到 observe，Store.upsert_worker_heartbeat 默认均写入 enforce。因此这项差异不阻断当前 Worker 运行。
- 后续独立清理两处探针，统一新建表、补列与已有列的默认值，重跑三种场景并核对显式 observe 仍然有效。

保留给原评审者作最终确认，本轮未签署通过。

### 末轮签核

Review 最终确认 · Antigravity · 阻断 · 2026-12-22T13:27:37+08:00

复核范围 · `I-07`、`I-28`

**未双签** · Fix 3 未明确通过，仍有未关闭的问题，Review 未确认最终版本。
